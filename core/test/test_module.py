import unittest

import base64
import os
import sys
import datetime as dt
p=os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
sys.path.insert(0, p)
from reg_my_ip_core import RegMyIP
from reg_my_ip_core.message_tools import encrypt_message, decrypt_message, InvalidMessage, MessageExpired

TEST_ENCRYPT_TOKEN = base64.urlsafe_b64encode(b"unit-test-encrypt-token-32bytes!").decode()


class TestMessageTools(unittest.TestCase):
    secret = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"

    def test_roundtrip(self):
        data = {"ip": "1.2.3.4"}
        message = encrypt_message(self.secret, data)
        self.assertEqual(decrypt_message(self.secret, message), data)

    def test_wrong_secret_rejected(self):
        message = encrypt_message(self.secret, {"ip": "1.2.3.4"})
        with self.assertRaises(InvalidMessage):
            decrypt_message("WRONGSECRETWRONGSECRETWRONGSECRE", message)

    def test_tampered_message_rejected(self):
        message = encrypt_message(self.secret, {"ip": "1.2.3.4"})
        tampered = message[:-5] + ("AAAAA" if not message.endswith("AAAAA") else "BBBBB")
        with self.assertRaises(InvalidMessage):
            decrypt_message(self.secret, tampered)

    def test_expired_message_rejected(self):
        sent_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=60)
        message = encrypt_message(self.secret, {"ip": "1.2.3.4"}, sent_at=sent_at)
        with self.assertRaises(MessageExpired):
            decrypt_message(self.secret, message)

    def test_future_message_rejected(self):
        sent_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=60)
        message = encrypt_message(self.secret, {"ip": "1.2.3.4"}, sent_at=sent_at)
        with self.assertRaises(MessageExpired):
            decrypt_message(self.secret, message)


class TestRegMyIP(unittest.TestCase):

    testRegIP = None

    @classmethod
    def setUpClass(cls):
        cls.testRegIP = RegMyIP.from_connection_str(os.getenv('mongo_conn_str'), "reg-my-ip-test", TEST_ENCRYPT_TOKEN)
        # print("setUpClass")
    
    @classmethod
    def tearDownClass(cls):
        cls.testRegIP.get_client().close()
        cls.testRegIP = None
        # print("tearDownClass")

    
    def setUp(self):
        # print("setUp start")
        if self.testRegIP.dbname in self.testRegIP.get_client().list_database_names():
            self.testRegIP.get_client().drop_database(self.testRegIP.dbname)
            # print(f"Complete clear the database[{self.testRegIP.dbname}] for test start up")
        # print("setUp done")
    
    
    def tearDown(self):
        # print("tearDown start")
        if self.testRegIP.dbname in self.testRegIP.get_client().list_database_names():
            self.testRegIP.get_client().drop_database(self.testRegIP.dbname)
            # print(f"Complete clear the database[{self.testRegIP.dbname}] when complete testing")
        # print("tearDown done")

    def get_confs(self)->[]:
        return list(self.testRegIP.get_db().get_collection("conf").find({}))
    
    def get_applications(self)->[]:
        return list(self.testRegIP.get_db().get_collection("applications").find({}))
    
    def get_machines(self)->[]:
        return list(self.testRegIP.get_db().get_collection("machines").find({}))
    
    def get_ip_list(self)->[]:
        return list(self.testRegIP.get_db().get_collection("ip-list").find({}))

    def test_basic_reg_my_ip(self):
        testing_group = "testing-group"
        group_discription = "testing description"
        self.assertFalse(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] not exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 0, "Assuming there is not group exists yet")
        self.assertEqual(len(self.get_confs()), 0, "Assuming there is not conf exists yet")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there is not machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        group = self.testRegIP.reg_group(testing_group, group_discription)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is not group exists yet")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is not conf exists yet")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there is not machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        view = group.view()
        self.assertEqual(view.keys(), {'_id', 'group', 'description', 'secret', 'version'})
        self.assertEqual(view['group'], testing_group)
        self.assertEqual(view['description'], group_discription)
        self.assertEqual(view['version'], 2, "Assume new group defaults to version 2")

        self.assertTrue(self.testRegIP.delete_group(testing_group))
        self.assertFalse(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] not exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 0, "Assuming there is not group exists yet")
        self.assertEqual(len(self.get_confs()), 0, "Assuming there is not conf exists yet")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there is not machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")


    def test_basic_machine(self):
        testing_group = "testing-group"
        group_discription = "testing description"
        machine_name = "m1"
        machine_description = "machine description"
        tags_default = ["tag1", "tag2"]
        self.assertFalse(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] not exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 0, "Assuming there is not group exists yet")
        self.assertEqual(len(self.get_confs()), 0, "Assuming there is not conf exists yet")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there is not machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        group = self.testRegIP.reg_group(testing_group, group_discription)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there no machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        machine = group.add_machine(machine_name, machine_description, tags_default)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 1, "Assuming there is one machine")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        view = machine.view()
        self.assertEqual(view.keys(), {'_id', 'group', 'name', 'description', 'tags', 'ip', 'secret', 'last_update', 'seq', 'signature'})
        self.assertEqual(view['group'], testing_group)
        self.assertEqual(view['name'], machine_name)
        self.assertEqual(view['description'], machine_description)
        self.assertEqual(view['tags'], tags_default)
        self.assertEqual(view['ip'], "0.0.0.0")

        
        machine_description = "new description"
        machine.edit_description(machine_description)
        view = machine.view()
        self.assertEqual(view.keys(), {'_id', 'group', 'name', 'description', 'tags', 'ip', 'secret', 'last_update', 'seq', 'signature'})
        self.assertEqual(view['group'], testing_group)
        self.assertEqual(view['name'], machine_name)
        self.assertEqual(view['description'], machine_description)
        self.assertEqual(view['tags'], tags_default)
        self.assertEqual(view['ip'], "0.0.0.0")

        new_tags=["tag3", "tag2"]
        remove_tags=["tag1"]
        tags_default = ["tag2", "tag3"]
        machine.edit_machine_tags(new_tags, remove_tags)
        view = machine.view()
        self.assertEqual(view.keys(), {'_id', 'group', 'name', 'description', 'tags', 'ip', 'secret', 'last_update', 'seq', 'signature'})
        self.assertEqual(view['group'], testing_group)
        self.assertEqual(view['name'], machine_name)
        self.assertEqual(view['description'], machine_description)
        self.assertEqual(view['tags'], tags_default)
        self.assertEqual(view['ip'], "0.0.0.0")

        new_tags=[]
        remove_tags=["tag4"]
        tags_default = ["tag2", "tag3"]
        with self.assertRaises(Exception):
            machine.edit_machine_tags(new_tags, remove_tags)
        view = machine.view()
        self.assertEqual(view.keys(), {'_id', 'group', 'name', 'description', 'tags', 'ip', 'secret', 'last_update', 'seq', 'signature'})
        self.assertEqual(view['group'], testing_group)
        self.assertEqual(view['name'], machine_name)
        self.assertEqual(view['description'], machine_description)
        self.assertEqual(view['tags'], tags_default)
        self.assertEqual(view['ip'], "0.0.0.0")

        group.remove_machine(machine_name)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there no machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")


    def test_basic_app(self):
        testing_group = "testing-group"
        group_discription = "testing description"
        app_name = "app1"
        app_description = "app description"
        self.assertFalse(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] not exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 0, "Assuming there is not group exists yet")
        self.assertEqual(len(self.get_confs()), 0, "Assuming there is not conf exists yet")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there is not machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        group = self.testRegIP.reg_group(testing_group, group_discription)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 0, "Assuming there is not application exists yet")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there no machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 0, "Assuming there is not ip-list exists yet")

        app = group.add_app(app_name, app_description)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 1, "Assuming there is one application")
        self.assertEqual(len(self.get_machines()), 0, "Assuming there no machine exists yet")
        self.assertEqual(len(self.get_ip_list()), 1, "Assuming there is one ip-list")

        self.assertEqual(self.get_applications()[0]['ips'], str(self.get_ip_list()[0]['_id']), "Assuming the ip list in ip-list matching")
        self.assertEqual(app.view().keys(), {'_id', 'group', 'name', 'description', 'secret', 'ips'},"Assuming the app field matches")
        self.assertEqual(app.view()['group'], testing_group)
        self.assertEqual(app.view()['name'], app_name)
        self.assertEqual(app.view()['description'], app_description)
        self.assertEqual(len(app.view()['secret']), 32, "Assume secret is created")

        ips = app.ips()
        self.assertEqual(ips.view().keys(), {'_id', 'ips', 'etag', 'last_update'},"Assuming the ip-list field matches")
        self.assertEqual(len(ips.view()['ips']), 0, "Assume ips is created")
        self.assertIsNotNone(ips.view()['etag'], "Assume etag is created")
        self.assertIsNotNone(ips.view()['last_update'], "Assume last_update is created")
  
        machine_name = "m1"
        machine_description = "machine description"
        tags_default = [f"used-by: {app_name}"]
        machine = group.add_machine(machine_name, machine_description, tags_default)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 1, "Assuming there is one application")
        self.assertEqual(len(self.get_machines()), 1, "Assuming there is one machine")
        self.assertEqual(len(self.get_ip_list()), 1, "Assuming there is one ip-list")

        self.assertEqual(self.get_applications()[0]['ips'], str(self.get_ip_list()[0]['_id']), "Assuming the ip list in ip-list matching")
        self.assertEqual(app.view().keys(), {'_id', 'group', 'name', 'description', 'secret', 'ips'},"Assuming the app field matches")
        self.assertEqual(app.view()['group'], testing_group)
        self.assertEqual(app.view()['name'], app_name)
        self.assertEqual(app.view()['description'], app_description)
        self.assertEqual(len(app.view()['secret']), 32, "Assume secret is created")

        ips = app.ips()
        self.assertEqual(ips.view().keys(), {'_id', 'ips', 'etag', 'last_update'},"Assuming the ip-list field matches")
        self.assertEqual(len(ips.view()['ips']), 1, "Assume ips is created")
        self.assertIsNotNone(ips.view()['etag'], "Assume etag is created")
        self.assertIsNotNone(ips.view()['last_update'], "Assume last_update is created")
        self.assertTrue(str(machine.id) in ips.view()['ips'], "Asumming the machine id is matching")
        self.assertEqual(machine_name, ips.view()['ips'][str(machine.id)]['name'], "Assuming the machine name is matching")
        self.assertEqual("0.0.0.0", ips.view()['ips'][str(machine.id)]['ip'], "Assuming the machine ip is matching")

        self.assertNotEqual(machine.view()['secret'], machine.refresh_secret().view()['secret'], "Assume the secret for machine is updated")
        self.assertNotEqual(app.view()['secret'], app.refresh_secret().view()['secret'], "Assume the secret for app is updated")

        # test edit ip
        new_ip="1.2.3.4"
        machine.edit_machine_ip(new_ip)
        self.assertTrue(self.testRegIP.group_exists(testing_group),f"Assumming group[{testing_group}] exists")
        self.assertEqual(len(self.testRegIP.list_groups()), 1, "Assuming there is one group")
        self.assertEqual(len(self.get_confs()), 1, "Assuming there is one conf")
        self.assertEqual(len(self.get_applications()), 1, "Assuming there is one application")
        self.assertEqual(len(self.get_machines()), 1, "Assuming there is one machine")
        self.assertEqual(len(self.get_ip_list()), 1, "Assuming there is one ip-list")

        self.assertEqual(self.get_applications()[0]['ips'], str(self.get_ip_list()[0]['_id']), "Assuming the ip list in ip-list matching")
        self.assertEqual(app.view().keys(), {'_id', 'group', 'name', 'description', 'secret', 'ips'},"Assuming the app field matches")
        self.assertEqual(app.view()['group'], testing_group)
        self.assertEqual(app.view()['name'], app_name)
        self.assertEqual(app.view()['description'], app_description)
        self.assertEqual(len(app.view()['secret']), 32, "Assume secret is created")

        ips = app.ips()
        self.assertEqual(ips.view().keys(), {'_id', 'ips', 'etag', 'last_update'},"Assuming the ip-list field matches")
        self.assertEqual(len(ips.view()['ips']), 1, "Assume ips is created")
        self.assertIsNotNone(ips.view()['etag'], "Assume etag is created")
        self.assertIsNotNone(ips.view()['last_update'], "Assume last_update is created")
        self.assertTrue(str(machine.id) in ips.view()['ips'], "Asumming the machine id is matching")
        self.assertEqual(machine_name, ips.view()['ips'][str(machine.id)]['name'], "Assuming the machine name is matching")
        self.assertEqual(new_ip, ips.view()['ips'][str(machine.id)]['ip'], "Assuming the machine ip is matching")





    def test_remove_machine_updates_app_ips(self):
        testing_group = "testing-group"
        app_name = "app1"
        group = self.testRegIP.reg_group(testing_group, "testing description")
        app = group.add_app(app_name, "app description")
        machine = group.add_machine("m1", "machine description", [f"used-by: {app_name}"])
        machine.edit_machine_ip("1.2.3.4")

        ips_view = app.ips().view()
        self.assertEqual(len(ips_view['ips']), 1, "Assume the machine is registered in the app ip-list")
        etag_before = ips_view['etag']

        group.remove_machine("m1")
        self.assertEqual(len(self.get_machines()), 0, "Assuming the machine is removed")
        ips_view = app.ips().view()
        self.assertEqual(len(ips_view['ips']), 0, "Assume the removed machine is no longer in the app ip-list")
        self.assertNotEqual(ips_view['etag'], etag_before, "Assume the etag is updated after machine removal")

        # removing a machine without used-by tags (or nonexistent) still returns True
        self.assertTrue(group.remove_machine("not-exists"))


    def test_group_version(self):
        testing_group = "testing-group"

        # unsupported version is rejected before creation
        with self.assertRaises(Exception):
            self.testRegIP.reg_group(testing_group, "testing description", version=3)
        self.assertFalse(self.testRegIP.group_exists(testing_group), "Assume group is not created when version is unsupported")

        # explicit supported version (legacy v1 still possible through the library)
        group = self.testRegIP.reg_group(testing_group, "testing description", version=1)
        self.assertEqual(group.view()['version'], 1)
        self.assertEqual(group.version, 1)

        # new groups default to version 2
        default_group = self.testRegIP.reg_group("default-group", "testing description")
        self.assertEqual(default_group.view()['version'], 2)
        self.assertEqual(default_group.version, 2)

        # groups created before the version field exists are treated as version 1
        legacy_group = "legacy-group"
        self.testRegIP.get_db().get_collection("conf").insert_one({
            "group": legacy_group,
            "description": "legacy description",
            "secret": "legacy-secret",
        })
        self.assertEqual(self.testRegIP.group(legacy_group).version, 1)

        # upgrade-from-v1 upgrades the group to version 2 (idempotent)
        upgraded = self.testRegIP.group(legacy_group).upgrade_from_v1()
        self.assertEqual(upgraded.view()['version'], 2)
        self.assertEqual(upgraded.version, 2)
        self.assertEqual(upgraded.upgrade_from_v1().view()['version'], 2)

    def test_v2_secret_encryption(self):
        group = self.testRegIP.reg_group("testing-group", "testing description", version=1)
        machine = group.add_machine("m1", "machine description", [])
        app = group.add_app("app1", "app description")
        group_secret = group.view()['secret']
        machine_secret = machine.view()['secret']
        app_secret = app.view()['secret']

        raw_group_secret = lambda name: self.testRegIP.get_db().get_collection("conf").find_one({"group": name})['secret']
        raw_machine_secret = lambda name: self.testRegIP.get_db().get_collection("machines").find_one({"name": name})['secret']
        raw_app_secret = lambda name: self.testRegIP.get_db().get_collection("applications").find_one({"name": name})['secret']

        # v1: secrets stored in plaintext
        self.assertEqual(raw_group_secret("testing-group"), group_secret)
        self.assertEqual(raw_machine_secret("m1"), machine_secret)
        self.assertEqual(raw_app_secret("app1"), app_secret)

        # a fully-legacy machine document (plaintext secret, no signed ip data)
        self.testRegIP.get_db().get_collection("machines").insert_one({
            "group": "testing-group", "name": "m-legacy", "description": "legacy",
            "tags": [], "ip": "9.9.9.9", "secret": "LEGACYSECRETLEGACYSECRETLEGACY12",
        })

        group.upgrade_from_v1()

        # upgrade applies ALL v2-era changes to legacy machines: encrypted
        # secret plus stamped last_update/seq/signature
        legacy = self.testRegIP.group("testing-group").machine("m-legacy")
        self.assertNotEqual(raw_machine_secret("m-legacy"), "LEGACYSECRETLEGACYSECRETLEGACY12")
        self.assertEqual(legacy.view()['secret'], "LEGACYSECRETLEGACYSECRETLEGACY12")
        self.assertEqual(legacy.view()['seq'], 1)
        self.assertEqual(legacy.ip_signature_status(), 'valid')
        # machines that already carry signed ip data keep it valid
        self.assertEqual(machine.ip_signature_status(), 'valid')

        # v2: secrets encrypted at rest, views still return the original secret
        self.assertNotEqual(raw_group_secret("testing-group"), group_secret)
        self.assertNotEqual(raw_machine_secret("m1"), machine_secret)
        self.assertNotEqual(raw_app_secret("app1"), app_secret)
        self.assertEqual(group.view()['secret'], group_secret)
        self.assertEqual(machine.view()['secret'], machine_secret)
        self.assertEqual(app.view()['secret'], app_secret)
        # re-loaded objects decrypt as well
        self.assertEqual(self.testRegIP.group("testing-group").view()['secret'], group_secret)
        self.assertEqual(self.testRegIP.group("testing-group").machine("m1").view()['secret'], machine_secret)
        self.assertEqual(self.testRegIP.group("testing-group").app("app1").view()['secret'], app_secret)

        # refreshed secrets stay encrypted at rest and decrypted on read
        new_machine_secret = machine.refresh_secret().view()['secret']
        self.assertNotEqual(new_machine_secret, machine_secret)
        self.assertEqual(len(new_machine_secret), 32)
        self.assertNotEqual(raw_machine_secret("m1"), new_machine_secret)

        # machines/apps created in a v2 group are encrypted from the start
        g2 = self.testRegIP.reg_group("testing-group-2", "testing description", version=2)
        g2_secret = g2.view()['secret']
        self.assertEqual(len(g2_secret), 32)
        self.assertNotEqual(raw_group_secret("testing-group-2"), g2_secret)
        m2_secret = g2.add_machine("m2", "machine description", []).view()['secret']
        self.assertEqual(len(m2_secret), 32)
        self.assertNotEqual(raw_machine_secret("m2"), m2_secret)
        a2_secret = g2.add_app("app2", "app description").view()['secret']
        self.assertEqual(len(a2_secret), 32)
        self.assertNotEqual(raw_app_secret("app2"), a2_secret)

        # v2 group operations require the encrypt token
        no_token = RegMyIP.from_connection_str(os.getenv('mongo_conn_str'), self.testRegIP.dbname)
        try:
            with self.assertRaises(Exception):
                no_token.group("testing-group").machine("m1")
        finally:
            no_token.get_client().close()

    def test_machine_ip_signature(self):
        group = self.testRegIP.reg_group("testing-group", "testing description")
        machine = group.add_machine("m1", "machine description", [f"used-by: app1"])
        app = group.add_app("app1", "app description")

        # created machines carry a valid signature over group/name/ip/last_update/seq
        view = machine.view()
        self.assertIn('last_update', view)
        self.assertIn('signature', view)
        self.assertEqual(view['seq'], 1)
        self.assertTrue(machine.verify_ip_signature())
        self.assertEqual(machine.ip_signature_status(), 'valid')

        # updating the ip refreshes last_update, increments seq and keeps the signature valid
        machine.edit_machine_ip("1.2.3.4")
        new_view = machine.view()
        self.assertEqual(new_view['ip'], "1.2.3.4")
        self.assertEqual(new_view['seq'], 2)
        self.assertNotEqual(new_view['signature'], view['signature'])
        self.assertTrue(machine.verify_ip_signature())

        # refreshing the secret re-creates the signature with the new key, seq unchanged
        machine.refresh_secret()
        self.assertEqual(machine.view()['seq'], 2)
        self.assertTrue(machine.verify_ip_signature())

        # tampering with the stored ip is detected and excluded from app ip lists
        self.testRegIP.get_db().get_collection("machines").update_one(
            {"group": "testing-group", "name": "m1"},
            {"$set": {"ip": "6.6.6.6"}}
        )
        self.assertEqual(machine.ip_signature_status(), 'invalid')
        self.assertFalse(machine.verify_ip_signature())
        app.update_app_ips()
        self.assertEqual(app.ips().view()['ips'], {}, "Assume tampered machine is excluded from the ip list")

        # the next legitimate update heals the record
        machine.edit_machine_ip("7.8.9.1")
        self.assertTrue(machine.verify_ip_signature())
        self.assertEqual(machine.view()['seq'], 3)
        self.assertEqual([v['ip'] for v in app.ips().view()['ips'].values()], ["7.8.9.1"])


if __name__ == '__main__':
    unittest.main()