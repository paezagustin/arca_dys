"""Private transport for the POS API, separate from browser sessions."""
import os
from ipaddress import ip_address, ip_network

from app.core import config

PREFIX = "/api/mostral/pos/v1"
_PRIVATE = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                                 "100.64.0.0/10", "fc00::/7")))
_LOOPBACK = tuple(map(ip_network, ("127.0.0.0/8", "::1/128")))


def is_pos_path(path):
    return path == PREFIX or path.startswith(PREFIX + "/")


def private_transport_allowed(request):
    production = config.ENV == "production"
    if request.client is None or (production and request.url.scheme != "https"):
        return False
    hosts = {host.strip().lower() for host in os.getenv("MOSTRAL_POS_HOSTS", "").split(",") if host.strip()}
    if len(request.headers.getlist("host")) != 1:
        return False
    try:
        if request.url.hostname not in hosts:
            return False
        address = ip_address(request.client.host)
        networks = [ip_network(cidr.strip()) for cidr in os.getenv("MOSTRAL_POS_CLIENT_NETWORKS", "").split(",")
                    if cidr.strip()]
    except ValueError:
        return False
    private = _PRIVATE if production else _PRIVATE + _LOOPBACK
    if any(not any(network.version == zone.version and network.subnet_of(zone) for zone in private)
           for network in networks):
        return False
    return any(address in network for network in networks)
