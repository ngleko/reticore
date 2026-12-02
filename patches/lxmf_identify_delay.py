#!/usr/bin/env python3
"""LXMF client fix used by Reticore: delay the propagation-node list request after identify.

Problem (seen on hardware, 2026-11-30): to fetch its messages from a propagation node, LXMF sends
the identify packet (about 200 bytes, 2 fragments on LoRa) and, right away, the message-list request
(1 frame). Through the Smart MeshCore Interface the small request can overtake the second fragment:
the node answers "no identity" (NomadNet: "Remote got no identity") and closes the link. Every retry
runs into the same race.

Fix: the request is sent LXMF_IDENTIFY_DELAY seconds after identify (default 12). Nothing else in
LXMF changes. A copy of the original file is kept next to it. Client side only: a propagation node
(lxmd) does not need it.

Run it with the Python of the virtual environment that runs NomadNet:
  python -I lxmf_identify_delay.py apply | remove | status
Exit status: 0 done (or nothing to do), 1 error, 3 this LXMF version is not the expected one
(the fix is not applied, LXMF is left untouched).
"""
import os
import py_compile
import shutil
import sys

MARK = "reticore-patch identify-delay"
BACKUP_SUFFIXES = (".before-identify-delay", ".avant-identify-delay")  # the second one: older French script

OLD = """                self.outbound_propagation_link.identify(identity)
                self.outbound_propagation_link.request(
                    LXMPeer.MESSAGE_GET_PATH,
                    [None, None], # Set both want and have fields to None to get message list
                    response_callback=self.message_list_response,
                    failed_callback=self.message_get_failed
                )
                self.propagation_transfer_state = LXMRouter.PR_REQUEST_SENT
"""
NEW = """                self.outbound_propagation_link.identify(identity)
                # reticore-patch identify-delay: on LoRa (Smart MeshCore Interface) the small list
                # request can overtake the 2-fragment identify packet, and the propagation node then
                # answers "no identity". Send the request LXMF_IDENTIFY_DELAY seconds later (default 12).
                _pr_link = self.outbound_propagation_link
                def _pr_send_list_request():
                    if _pr_link is None or _pr_link.status != RNS.Link.ACTIVE: return
                    _pr_link.request(
                        LXMPeer.MESSAGE_GET_PATH,
                        [None, None], # Set both want and have fields to None to get message list
                        response_callback=self.message_list_response,
                        failed_callback=self.message_get_failed
                    )
                    self.propagation_transfer_state = LXMRouter.PR_REQUEST_SENT
                _pr_timer = threading.Timer(float(os.environ.get("LXMF_IDENTIFY_DELAY", "12")), _pr_send_list_request)
                _pr_timer.daemon = True
                _pr_timer.start()
"""


def target():
    import LXMF
    from LXMF._version import __version__
    return os.path.join(os.path.dirname(LXMF.__file__), "LXMRouter.py"), __version__


def main(action):
    path, version = target()
    text = open(path, encoding="utf-8").read()
    applied = MARK in text
    if action == "status":
        print(f"{'applied' if applied else 'not applied'} (LXMF {version})")
        return 0
    if action == "apply":
        if applied:
            print(f"already applied (LXMF {version})")
            return 0
        if text.count(OLD) != 1:
            print(f"LXMF {version}: expected code not found, fix not applied (LXMF left untouched)")
            return 3
        backup = path + BACKUP_SUFFIXES[0]
        shutil.copy2(path, backup)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace(OLD, NEW))
        try:
            py_compile.compile(path, doraise=True)
        except py_compile.PyCompileError as e:
            shutil.copy2(backup, path)
            print(f"compile error, original file restored: {e}")
            return 1
        print(f"applied (LXMF {version}); original kept as {os.path.basename(backup)}")
        return 0
    if action == "remove":
        if not applied:
            print(f"not applied (LXMF {version}): nothing to remove")
            return 0
        for suffix in BACKUP_SUFFIXES:
            if os.path.exists(path + suffix):
                shutil.copy2(path + suffix, path)
                os.remove(path + suffix)
                print(f"removed: original LXMF {version} restored")
                return 0
        print("no copy of the original file found: reinstall LXMF (./install.sh --force)")
        return 1
    print(__doc__.split("\n\n")[-2])
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "status"))
