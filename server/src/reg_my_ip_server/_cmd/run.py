import reg_my_ip_server as server
from j_vault_http_client_xethhung12 import client
def main():
    client.load_to_env()
    server.launch()
