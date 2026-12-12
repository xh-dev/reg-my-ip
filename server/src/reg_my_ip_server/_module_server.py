import json
import uvicorn
from fastapi import FastAPI, Response, status, Request
import os
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from reg_my_ip_core import RegMyIP

app = FastAPI()
reg = RegMyIP.from_connection_str(os.getenv("mongo_conn_str"), os.getenv("db_name"))

# Add middleware to handle proxy headers and get the correct client IP.
# TRUSTED_HOSTS should be a comma-separated string of trusted proxy IPs.
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=os.getenv("TRUSTED_HOSTS", "*"))

# v1 API. The un-prefixed /api/... paths are kept as legacy aliases of /api/v1/...
# (same handler registered on both routes). /api/v2/... will be added later.
@app.get("/api/v1/group/{group_name}/machine/{machine_name}/token/{token}/ip/{ip}")
@app.get("/api/group/{group_name}/machine/{machine_name}/token/{token}/ip/{ip}")
def register_machine_ip(group_name: str, machine_name: str, token: str, ip: str, response: Response):
    if reg.group_exists(group_name) == False:
        print("not found group")
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    else:
        group = reg.group(group_name)
        if group.machine_exists(machine_name) == False:
            print("not found machine")
            return Response(status_code=status.HTTP_400_BAD_REQUEST)
        else:
            machine = group.machine(machine_name)
            # Verify the token before mutating anything
            if machine.view()['secret'] != token:
                print("invalid token")
                return Response(status_code=status.HTTP_400_BAD_REQUEST)
            try:
                view = machine.edit_machine_ip(ip).view()
            except Exception:
                print("invalid ip")
                return Response(status_code=status.HTTP_400_BAD_REQUEST)
            return {"machine": view['name'], "group": view['group'], "ip": view['ip']}

@app.get("/api/v1/group/{group_name}/machine/{machine_name}/token/{token}/my-ip")
@app.get("/api/group/{group_name}/machine/{machine_name}/token/{token}/my-ip")
def register_machine_ip_with_request_ip(group_name: str, machine_name: str, token: str, request: Request):
    client_ip = request.client.host
    return register_machine_ip(group_name, machine_name, token, client_ip, response=Response())

@app.get("/api/v1/my-ip")
@app.get("/api/my-ip")
def get_my_ip(request: Request):
    client_ip = request.client.host
    return {"ip": client_ip}

@app.get("/api/v1/group/{group_name}/app/{app_name}/token/{token}")
@app.get("/api/group/{group_name}/app/{app_name}/token/{token}")
def get_app_info(group_name: str, app_name: str, token: str, request: Request):
    if reg.group_exists(group_name) == False:
        print("not found group")
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    else:
        group = reg.group(group_name)
        if group.app_exists(app_name) == False:
            print("not found app")
            return Response(status_code=status.HTTP_400_BAD_REQUEST)
        else:
            app =group.app(app_name)
            view = app.view()
            if view['secret'] != token:
                print("invalid token")
                return Response(status_code=status.HTTP_400_BAD_REQUEST)
            else:
                ip_list_view = app.ips().view()
                etag = ip_list_view['etag']

                # Check against client's ETag
                if request.headers.get("if-none-match") == f'"{etag}"':
                    return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": f'"{etag}"'})

                ips = ip_list_view['ips']
                response_data = {"data": [{"name": ips[key]['name'], "ip": ips[key]['ip']} for key in ips], "last_update": ip_list_view['last_update'], "etag": f'{etag}'}
                # Use Response to set headers
                return Response(content=json.dumps(response_data), media_type="application/json", headers={"ETag": f'"{etag}"'})


def launch():
    uvicorn.run(app, host="0.0.0.0", port=8000)