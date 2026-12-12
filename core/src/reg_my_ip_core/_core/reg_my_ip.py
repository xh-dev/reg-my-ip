from pymongo import MongoClient
from reg_my_ip_core.totp_tools import gen_secret
from reg_my_ip_core.tx_tools import do_tx
from bson.objectid import ObjectId
import datetime as dt
from zoneinfo import ZoneInfo
import hashlib
import json
import logging
from reg_my_ip_core.digest_tools import md5_hash
from reg_my_ip_core.secret_tools import encrypt_secret, decrypt_secret, sign_machine_ip, verify_machine_ip_signature
import ipaddress

logger = logging.getLogger("reg_my_ip_core")

# Group schema versions. Version 2 (the default for new groups) stores the
# group/machine/app secrets encrypted at rest with the server encrypt token;
# version 1 (legacy) stores them in plaintext. Documents without a version
# field predate versioning and are treated as version 1.
DEFAULT_GROUP_VERSION = 2
LEGACY_GROUP_VERSION = 1
SUPPORTED_GROUP_VERSIONS = [1, 2]


def ip_data_status(machine_view: dict) -> str:
    """Integrity status of a machine view's stored ip data.

    Returns 'valid', 'invalid' (possible tampering) or 'missing' (machine not
    yet migrated to signed ip data).
    """
    if any(k not in machine_view for k in ('signature', 'last_update', 'seq')):
        return 'missing'
    ok = verify_machine_ip_signature(
        machine_view['secret'], machine_view['group'], machine_view['name'],
        machine_view['ip'], machine_view['last_update'], machine_view['seq'],
        machine_view['signature']
    )
    return 'valid' if ok else 'invalid'


class MongoClinetBased:
    def get_client(self):
        pass

class RegMyIP(MongoClinetBased):
    @staticmethod
    def from_connection_str(connection_str, name, encrypt_token=None)->'RegMyIP':
        client = MongoClient(connection_str) 
        return RegMyIP(client, name, encrypt_token)

    def __init__(self, client, dbname, encrypt_token=None):
        self.client = client
        self.dbname = dbname
        self.encrypt_token = encrypt_token

    def require_encrypt_token(self):
        if self.encrypt_token is None:
            raise Exception("Encrypt token not configured, set the ENCRYPT_TOKEN environment variable (generate one with `reg-my-ip token`)")
        return self.encrypt_token
    
    def get_client(self):
        return self.client

    def get_db(self):
        return self.client.get_database(self.dbname)
    
    @do_tx()
    def list_groups(self, session=None)->[str]:
        return [g['group'] for g in self.get_db().get_collection("conf").find({}, session=session)]

    @do_tx()
    def group_exists(self, group, session=None)->bool:
        return self.get_db().get_collection("conf").find_one({"group":group}, session=session) is not None

    @do_tx()
    def reg_group(self, group: str, description: str, version: int = DEFAULT_GROUP_VERSION, session=None)->'Group':
        if version not in SUPPORTED_GROUP_VERSIONS:
            raise Exception(f"Group version[{version}] not supported, supported versions: {SUPPORTED_GROUP_VERSIONS}")
        if self.group_exists(group, session=session):
            raise Exception(f"Group[{group}] already exists")

        secret = gen_secret()
        if version >= 2:
            secret = encrypt_secret(self.require_encrypt_token(), secret)
        rs = self.get_db().get_collection("conf").insert_one({
            "group": group,
            "description": description,
            "secret": secret,
            "version": version,
        }, session=session)
        return Group(self, rs.inserted_id, session=session)

    @do_tx()
    def group(self, group: str, session=None)->'Group':
        if self.group_exists(group, session=session) == False:
            raise Exception(f"Group[{group}] not exists")
        return Group.by_name(self, group, session=session)
    
    @do_tx()
    def delete_group(self, group: str, session=None)->bool:
        if self.group_exists(group, session=session):
            self.get_db().get_collection("conf").delete_many({"group":group}, session=session)
            self.get_db().get_collection("machines").delete_many({"group":group}, session=session)
            for id in [ObjectId(var1['ips']) for var1 in self.get_db().get_collection("applications").find({"group":group}, session=session)]:
                self.get_db().get_collection("ip-list").delete_one({"_id":id}, session=session)
            self.get_db().get_collection("applications").delete_many({"group":group}, session=session) 

        return True


class Group(MongoClinetBased):
    @staticmethod
    def by_name(reg_my_ip: 'RegMyIP', name: str, session=None)->'Group':
        conf = reg_my_ip.get_db().get_collection("conf").find_one({"group":name}, session=session)
        return Group(reg_my_ip, conf['_id'], session=session)


    def __init__(self, reg_my_ip: RegMyIP, id: ObjectId, session=None):
        self.reg_my_ip=reg_my_ip
        self.id=id
        view = self.view(session=session)
        self.name = view['group']
        # groups created before the version field was introduced default to version 1
        self.version = view.get('version', LEGACY_GROUP_VERSION)
    
    def get_client(self):
        return self.reg_my_ip.get_client()

    def _encode_secret(self, secret: str) -> str:
        """Encrypt a machine/app secret for storage when the group version requires it."""
        if self.version >= 2:
            return encrypt_secret(self.reg_my_ip.require_encrypt_token(), secret)
        return secret

    def _decode_secret(self, secret: str) -> str:
        """Decrypt a stored machine/app secret when the group version requires it."""
        if self.version >= 2:
            return decrypt_secret(self.reg_my_ip.require_encrypt_token(), secret)
        return secret

    @do_tx()
    def view(self, session=None):
        rs= self.reg_my_ip.get_db().get_collection("conf").find_one({"_id": self.id}, session=session)
        if rs is not None and rs.get('version', LEGACY_GROUP_VERSION) >= 2:
            # the version is read from the document itself: view() also runs
            # during __init__, before self.version is available
            rs['secret'] = decrypt_secret(self.reg_my_ip.require_encrypt_token(), rs['secret'])
        return rs

    @do_tx()
    def machine_exists(self, machine, session=None)->bool:
        return self.reg_my_ip.get_db().get_collection("machines").find_one({"group":self.name, "name": machine}, session=session) is not None

    @do_tx()
    def machine(self, machine, session=None)->'Machine':
        if self.machine_exists(machine, session=session) == False:
            raise Exception(f"Machine[{machine}] not exists")
        view = self.reg_my_ip.get_db().get_collection("machines").find_one({"group":self.name, "name": machine}, session=session)
        return Machine(self, view['_id'], session=session)

    @do_tx()
    def machines(self, session=None)->['Machine']:
        return [Machine(self, m['_id'], session=session) for m in self.reg_my_ip.get_db().get_collection("machines").find({"group":self.name}, session=session)]

    @do_tx()
    def remove_machine(self, name: str, session=None):
        machine_doc = self.reg_my_ip.get_db().get_collection("machines").find_one({"group":self.name, "name": name}, session=session)
        self.reg_my_ip.get_db().get_collection("machines").delete_one({"group":self.name, "name": name}, session=session)
        if machine_doc is not None:
            # refresh the ip-list of apps that referenced the removed machine
            for app_name in [tag[len('used-by: '):] for tag in machine_doc['tags'] if tag.startswith('used-by: ')]:
                if self.app_exists(app_name, session=session):
                    self.app(app_name, session=session).update_app_ips(session=session)
        return True

    @do_tx()
    def apps(self, session=None)->[str]:
        return [ Application.by_name(self, var1['name'], session=session).view(session=session)['name'] for var1 in self.reg_my_ip.get_db().get_collection("applications").find({"group":self.name}, session=session)]

    @do_tx()
    def add_machine(self, name: str, description: str, tags: [str], session=None):
        if self.machine_exists(name, session=session) == True:
            raise Exception(f"Machine[{name}] already exists")

        secret = gen_secret()
        last_update = dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat()
        id=self.reg_my_ip.get_db().get_collection("machines").insert_one(
            {
                "group":self.name,
                "name": name,
                "description": description,
                "tags": tags,
                "ip": "0.0.0.0",
                "last_update": last_update,
                "seq": 1,
                "secret": self._encode_secret(secret),
                "signature": sign_machine_ip(secret, self.name, name, "0.0.0.0", last_update, 1)
            }, session=session
        ).inserted_id

        self.update_ips_by_machine(self.machine(name, session=session), session=session)
        return Machine(self, id, session=session)
    
    @do_tx()
    def app(self, name, session=None)->'Application':
        if not self.app_exists(name,session=session):
            raise Exception(f"Application[{name}] not exists")
        return Application(self, self.reg_my_ip.get_db().get_collection("applications").find_one({"group":self.name, "name": name}, session=session)['_id'], session=session)
            
        
    @do_tx()
    def app_exists(self, app, session=None)->bool:
        return self.reg_my_ip.get_db().get_collection("applications").find_one({"group":self.name, "name": app}, session=session) is not None

    @do_tx()
    def add_new_ip_list(self, session=None):
        data={}   
        return IPList(self, self.reg_my_ip.get_db().get_collection("ip-list").insert_one({
            "ips": data,
            "etag": md5_hash(json.dumps(data)),
            "last_update": dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat()
        }, session=session).inserted_id, session=session)

    @do_tx()
    def add_app(self, name: str, description: str, session=None)->'Application':
        if self.app_exists(name, session=session) == True:
            raise Exception(f"Application[{name}] already exists")
        id=self.reg_my_ip.get_db().get_collection("applications").insert_one(
            {
                "group":self.name,
                "name": name,
                "description": description,
                "secret": self._encode_secret(gen_secret()),
                "ips": str(self.add_new_ip_list(session=session).id)
            }, session=session
        ).inserted_id
        app= Application(self,id, session=session)
        app.update_app_ips(session=session)

        return app
    
    @do_tx()
    def edit_description(self, description: str, session=None):
        self.reg_my_ip.get_db().get_collection("conf").find_one_and_update(
            {"_id": self.id},
            {"$set": {"description": description}},
            session=session
        )
        return self

    @do_tx()
    def upgrade_from_v1(self, session=None):
        """Upgrade a version-1 (or pre-versioning) group to version 2.

        Encrypts the group secret and all machine and application secrets of
        the group with the server encrypt token, and stamps the signed ip data
        (last_update, seq, signature) on machines that do not carry it yet.
        Idempotent: a group already at version 2 or above is left untouched.
        """
        conf = self.view(session=session)  # still v1 here, so secret is plaintext
        if conf.get('version', LEGACY_GROUP_VERSION) >= 2:
            return self
        token = self.reg_my_ip.require_encrypt_token()

        machines = self.reg_my_ip.get_db().get_collection("machines")
        for m in machines.find({"group": self.name}, session=session):
            # m['secret'] is plaintext here (v1 group)
            update = {"secret": encrypt_secret(token, m['secret'])}
            if any(k not in m for k in ('last_update', 'seq', 'signature')):
                # the signature is keyed by the plaintext secret, so it stays
                # valid across the secret encryption
                last_update = m.get('last_update', dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat())
                seq = m.get('seq', 1)
                update.update({
                    "last_update": last_update,
                    "seq": seq,
                    "signature": sign_machine_ip(m['secret'], self.name, m['name'], m['ip'], last_update, seq),
                })
            machines.update_one({"_id": m['_id']}, {"$set": update}, session=session)
        applications = self.reg_my_ip.get_db().get_collection("applications")
        for a in applications.find({"group": self.name}, session=session):
            applications.update_one(
                {"_id": a['_id']},
                {"$set": {"secret": encrypt_secret(token, a['secret'])}},
                session=session
            )

        # the version flip and the group secret encryption must land together:
        # view() decides whether to decrypt based on the stored version
        self.reg_my_ip.get_db().get_collection("conf").update_one(
            {"_id": self.id},
            {"$set": {"version": 2, "secret": encrypt_secret(token, conf['secret'])}},
            session=session
        )
        self.version = 2
        return self


    @do_tx()
    def remove_app(self, name: str, session=None):
        if self.app_exists(name, session=session):
            ip_list_id = self.app(name, session=session).view(session=session)['ips']
            self.reg_my_ip.get_db().get_collection("ip-list").delete_one({"_id":ObjectId(ip_list_id)}, session=session)
        self.reg_my_ip.get_db().get_collection("applications").delete_one({"group":self.name, "name": name}, session=session)
        return True
    
    @do_tx()
    def ip_list_exists(self, id: ObjectId, session=None):
        return self.reg_my_ip.get_db().get_collection("ip-list").find_one({"_id": id}, session=session) is not None

    @do_tx()
    def ip_list(self, id: ObjectId, session=None):
        if self.ip_list_exists(id, session=session) == False:
            raise Exception(f"IPList[{id} not exists")
        return IPList(self, id, session=session)

    @do_tx()     
    def update_ips_by_machine(self, machine, session=None):
        machine_view = machine.view(session=session)
        list_of_app=[var1[len('used-by: '):] for var1 in machine_view['tags'] if var1.startswith('used-by: ')]
        for app_name in list_of_app:
            if self.app_exists(app_name, session=session) == False:
                continue
            self.app(app_name, session=session)\
                .update_app_ips(session=session)
        
class IPList(MongoClinetBased):
    def __init__(self, group: Group, id: ObjectId, session=None):
        self.group=group
        self.reg_my_ip=group.reg_my_ip
        self.id=ObjectId(id)
        v = self.view(session=session)
        self.etag = v['etag']
        self.last_update = v['last_update']


    def get_client(self):
        return self.reg_my_ip.get_client()

    @do_tx()
    def view(self, session=None):
        v = self.reg_my_ip.get_db().get_collection("ip-list").find_one({"_id": self.id}, session=session)
        return v
    

        
class Application:
    @do_tx()
    def by_name(group: 'Group', name: str, session=None)->'Application':
        return Application(group, group.reg_my_ip.get_db().get_collection("applications").find_one({"group": group.name, "name": name}, session=session)['_id'], session=session)

    def __init__(self, group: Group, id: ObjectId, session=None):
        self.group=group
        self.reg_my_ip=group.reg_my_ip
        self.id=id
        v = self.view(session=session)
        self.name = v['name']

    def get_client(self):
        return self.reg_my_ip.get_client()
    
    @do_tx()
    def view(self, session=None):
        rs= self.reg_my_ip.get_db().get_collection("applications").find_one({"_id": self.id}, session=session)
        if rs is not None:
            # v2 groups store the secret encrypted at rest
            rs['secret'] = self.group._decode_secret(rs['secret'])
        return rs

    @do_tx()
    def edit_description(self, description: str, session=None):
        self.reg_my_ip.get_db().get_collection("applications").find_one_and_update(
            {"_id": self.id},
            {"$set": {"description": description}},
            session=session
        )
        return self
    
    @do_tx()
    def refresh_secret(self, session=None):
        self.reg_my_ip.get_db().get_collection("applications").find_one_and_update(
            {"group": self.group.name, "name": self.name},
            { "$set": {"secret": self.group._encode_secret(gen_secret())}},
            session=session
        )
        return self

    @do_tx()
    def update_app_ips(self, session=None)->'Application':
        view = self.view(session=session)
        app_name = view['name']
        ip_list = self.ips(session=session).view(session=session)

        machines = self.group.machines(session=session)
        
        ips={}
        etag=ip_list['etag']
        last_update=ip_list['last_update']

        # add missing machine
        for machine in machines:
            machine_view = machine.view(session=session)
            if sum([ 1 for tag in machine_view['tags'] if tag == f'used-by: {app_name}']) == 0:
                continue
            status = ip_data_status(machine_view)
            if status == 'invalid':
                # replayed/tampered stored ip data never reaches consumers
                logger.warning("machine %r ip data signature invalid, excluded from app %r ip list (possible tampering)", machine_view['name'], app_name)
                continue
            if status == 'missing':
                logger.warning("machine %r ip data not signed yet, run scripts/migrate_add_machine_ip_signature.py", machine_view['name'])
            ips[str(machine_view['_id'])] = {"name": machine_view['name'], "ip": machine_view['ip']}

        md5=md5_hash(json.dumps(ips))
        if md5 != etag:
            last_update = dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat()
            self.reg_my_ip.get_db().get_collection("ip-list").update_one(
                {"_id": ip_list['_id']},
                {"$set": {"ips":ips, "etag": md5, "last_update": last_update}},
                session=session
            )
        return self

    @do_tx()
    def ips(self, session=None)->'IPList':
        view = self.view(session=session)
        return self.group.ip_list(ObjectId(view['ips']), session=session)
    


class Machine(MongoClinetBased):

    @do_tx()
    def by_name(group: 'Group', name: str, session=None)->'Machine':
        return Machine(group, group.reg_my_ip.get_db().get_collection("machines").find_one({"group": group.name, "name": name}, session=session)['_id'], session=session)


    def __init__(self, group: Group, id: ObjectId, session=None):
        self.group=group
        self.reg_my_ip=group.reg_my_ip
        self.id=id
        view = self.view(session=session)
        self.name = view['name']

    def get_client(self):
        return self.reg_my_ip.get_client()

    
    @do_tx()
    def view(self, session=None):
        rs= self.reg_my_ip.get_db().get_collection("machines").find_one({"_id": self.id}, session=session)
        if rs is not None:
            # v2 groups store the secret encrypted at rest
            rs['secret'] = self.group._decode_secret(rs['secret'])
        return rs
        
    @do_tx()
    def edit_description(self, description: str, session=None):
        self.reg_my_ip.get_db().get_collection("machines").find_one_and_update(
            {"group": self.group.name, "name": self.name},
            { "$set": {"description": description}},
            session=session
        )
        return self

    @do_tx()
    def refresh_secret(self, session=None):
        view = self.view(session=session)
        secret = gen_secret()
        # the ip-data signature is keyed by the secret, so it must be re-created
        last_update = view.get('last_update', dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat())
        seq = view.get('seq', 1)
        self.reg_my_ip.get_db().get_collection("machines").find_one_and_update(
            {"group": self.group.name, "name": self.name},
            { "$set": {
                "secret": self.group._encode_secret(secret),
                "last_update": last_update,
                "seq": seq,
                "signature": sign_machine_ip(secret, self.group.name, self.name, view['ip'], last_update, seq)
            }},
            session=session
        )
        return self


    @do_tx()
    def ip_signature_status(self, session=None)->str:
        """Integrity status of the stored ip data: 'valid', 'invalid' or 'missing'."""
        return ip_data_status(self.view(session=session))

    @do_tx()
    def verify_ip_signature(self, session=None)->bool:
        """Verify the integrity signature of the stored ip data."""
        return self.ip_signature_status(session=session) == 'valid'


    @do_tx()
    def edit_machine_tags(self, to_be_added: [str], to_be_removed: [str], session=None):
        machine = self.reg_my_ip.get_db().get_collection("machines").find_one(
            {"group": self.group.name, "name": self.name}, session=session
        )

        affected_apps = []

        tags = machine['tags']
        for var1 in to_be_removed:
            if var1.startswith('used-by: '):
                affected_apps.append(var1[len('used-by: '):])
            tags.remove(var1)
        for var1 in to_be_added:
            if var1 not in tags:
                if var1.startswith('used-by: '):
                    affected_apps.append(var1[len('used-by: '):])
                tags.append(var1)
        
        self.reg_my_ip.get_db().get_collection("machines").find_one_and_update(
            {"group": self.group.name, "name": self.name},
            { "$set": {"tags": tags}},
            session=session
        )
        for app_name in affected_apps:
            if self.group.app_exists(app_name, session=session):
                self.group.app(app_name, session=session).update_app_ips(session=session)

        return self
        
    @do_tx()
    def edit_machine_ip(self, ip: str, session = None):
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            raise Exception(f"IP[{ip}] not valid")

        view = self.view(session=session)
        last_update = dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat()

        # write guard: alert on suspicious stored state, then overwrite (the
        # update below re-signs the record and heals it)
        if ip_data_status(view) == 'invalid':
            logger.warning("stored ip data of machine %r failed signature verification before update (possible tampering), re-signing", self.name)
        try:
            if view.get('last_update') and dt.datetime.fromisoformat(view['last_update']) > dt.datetime.fromisoformat(last_update):
                logger.warning("stored last_update of machine %r is in the future (possible tampering or clock skew)", self.name)
        except ValueError:
            logger.warning("stored last_update of machine %r is malformed", self.name)

        seq = view.get('seq', 0) + 1
        self.reg_my_ip.get_db().get_collection("machines").find_one_and_update(
            {"group": self.group.name, "name": self.name},
            { "$set": {
                "ip": ip,
                "last_update": last_update,
                "seq": seq,
                "signature": sign_machine_ip(view['secret'], self.group.name, self.name, ip, last_update, seq)
            }},
            session=session
        )
        # sequence high-water mark: an external log of these lines anchors the
        # latest state outside the database (rollback detection)
        logger.info("machine ip updated group=%r name=%r ip=%r seq=%d", self.group.name, self.name, ip, seq)

        self.group.update_ips_by_machine(self, session=session)
        return self