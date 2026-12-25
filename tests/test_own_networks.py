"""url_safety: this computer's own network is local, by its public addresses too; config.py runs no git.

Run from the repository root: python3 -m pytest tests/test_own_networks.py -v
"""
from __future__ import annotations

import ipaddress
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import url_safety  # noqa: E402

IFCONFIG = """en0: flags=8863<UP,BROADCAST> mtu 1500
\tether 02:00:00:aa:bb:cc
\tinet6 fe80::1c2b:3d4e:5f60:7182%en0 prefixlen 64 secured scopeid 0xe
\tinet6 2601:db00:1:2::5 prefixlen 64 autoconf secured
\tinet 198.41.0.4 netmask 0xffffff00 broadcast 198.41.0.255
"""
IP_ADDR = "2: eth0    inet 198.41.0.4/24 brd 198.41.0.255 scope global eth0\\n2: eth0    inet6 2601:db00:1:2::5/64 scope global"
OLD_IFCONFIG = """eth0  Link encap:Ethernet  HWaddr 02:00:00:aa:bb:cc
      inet addr:198.41.0.4  Bcast:198.41.0.255  Mask:255.255.255.0
      inet6 addr: 2601:db00:1:2::5/64 Scope:Global
"""
IPCONFIG = """   IPv6 Address. . . . . . . . . . . : 2601:db00:1:2::5
   IPv4 Address. . . . . . . . . . . : 198.41.0.4
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
"""


class OwnNetworks(unittest.TestCase):
    def own(self, text):
        ips = url_safety._addresses_in(text)
        nets = tuple(ipaddress.ip_network(f"{ip}/{32 if ip.version == 4 else 64}", strict=False) for ip in ips)
        return mock.patch.object(url_safety, "_own_networks", lambda: nets)

    def test_our_addresses_and_ipv6_neighbours_are_local(self):
        for text in (IFCONFIG, OLD_IFCONFIG, IP_ADDR, IPCONFIG):
            with self.own(text):
                for url in ("http://[2601:db00:1:2::5]/", "http://[2601:db00:1:2:aaaa::1]:8080/", "http://198.41.0.4/"):
                    self.assertTrue(url_safety.internal_url_reason(url), (url, text))
                for url in ("http://[2601:db00:1:3::1]/", "http://198.41.0.5/", "http://8.8.8.8/"):
                    self.assertEqual(url_safety.internal_url_reason(url), "", (url, text))

    def test_a_neighbour_in_our_own_6to4_network_is_local(self):
        # 2002:c629:4::/48 belongs to 198.41.0.4, which here is the router, not us.
        with self.own("    inet6 2002:c629:4:1::5 prefixlen 64\n"):
            for url, local in (("http://[2002:c629:4:1::9]/", True), ("http://[2002:c629:4:2::9]/", False), ("http://[2002:a00:1::]/", True)):
                self.assertEqual(bool(url_safety.internal_url_reason(url)), local, url)

    def test_it_is_read_from_this_computer(self):
        url_safety._own = (float("-inf"), ())
        nets = url_safety._own_networks()
        ran = [c for c in url_safety._interface_commands() if Path(c[0]).exists()]
        if ran:  # a stripped container has none of them; the address we'd send from is left then
            self.assertTrue(nets, ran)

    def test_only_the_systems_own_programs_run_and_not_from_the_vault(self):
        """On Windows a bare name is looked up in the current folder first: a vault could bring an ipconfig.exe."""
        for cmd in url_safety._interface_commands():
            self.assertTrue(Path(cmd[0]).is_absolute(), cmd)
        with mock.patch.object(url_safety.subprocess, "run", side_effect=OSError) as run:
            url_safety._own = (float("-inf"), ())
            url_safety._own_networks()
        url_safety._own = (float("-inf"), ())
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["cwd"], str(Path(call.args[0][0]).parent))
        self.assertTrue(run.called)

    def test_no_list_and_no_route_is_not_an_error(self):
        with mock.patch.object(url_safety, "_interface_commands", lambda: [["/nowhere/ifconfig"]]), \
                mock.patch.object(url_safety.socket, "socket", side_effect=OSError):
            url_safety._own = (float("-inf"), ())
            self.assertEqual(url_safety._own_networks(), ())
        url_safety._own = (float("-inf"), ())

    def test_config_starts_no_program(self):
        """git runs programs that a repository names, and the default config can lie inside a vault."""
        src = (ROOT / "bin" / "lib" / "config.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"\bimport subprocess\b|os\.system|Popen")


if __name__ == "__main__":
    unittest.main()
