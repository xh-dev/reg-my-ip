from j_vault_http_client_xethhung12 import client
def main():
    client.load_to_env()
    # Import after load_to_env() so _module_server reads the populated env vars
    from reg_my_ip_server import _module_server as server
    server.launch()
