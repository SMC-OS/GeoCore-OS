"""Fill an EXISTING demonstration workspace with the synthetic pilot kitchen.

  GEOCORE_DEMO_EMAIL=... GEOCORE_DEMO_PASSWORD=... python -m scripts.qa.seed_demo_kitchen --api http://127.0.0.1:8000 --confirm-demo-workspace "Name of the workspace"

It creates no account and changes no settings. It refuses to run unless the
name you give matches the workspace you sign in to and contains "demo", so it
cannot fill a real company with made-up jobs. Everything is labelled DEMO."""

import argparse
import json
import os
import sys
import uuid
from urllib import error, request

from scripts.qa import stone_journey


class Api:
    def __init__(self, base):
        self.base, self.token = base.rstrip("/") + "/api/v1", None

    def __call__(self, method, path, status, json_body=None, files=None, **kw):
        body, headers = kw.get("json", json_body), {}
        data = None
        if files:
            name, content = files["file"]
            mark = uuid.uuid4().hex
            headers["Content-Type"] = f"multipart/form-data; boundary={mark}"
            data = f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/pdf\r\n\r\n'.encode() + content + f"\r\n--{mark}--\r\n".encode()
        elif body is not None:
            headers["Content-Type"], data = "application/json", json.dumps(body).encode()
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            with request.urlopen(request.Request(self.base + path, data=data, headers=headers, method=method), timeout=60) as r:
                code, raw = r.status, r.read()
        except error.HTTPError as exc:
            code, raw = exc.code, exc.read()
        if code != status:
            raise SystemExit(f"{method} {path} returned {code}, expected {status}: {raw[:300].decode(errors='replace')}")
        return type("Response", (), {"json": staticmethod(lambda: json.loads(raw))})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", required=True)
    parser.add_argument("--confirm-demo-workspace", required=True)
    args = parser.parse_args(argv)
    api = Api(args.api)
    api.token = api("POST", "/auth/login", 200, json={"email": os.environ["GEOCORE_DEMO_EMAIL"], "password": os.environ["GEOCORE_DEMO_PASSWORD"]}).json()["access_token"]
    name = api("GET", "/tenants/me/profile", 200).json()["name"]
    if name != args.confirm_demo_workspace or "demo" not in name.lower():
        raise SystemExit("Refused: the workspace name does not match, or does not contain 'demo'")
    facts = stone_journey.run(api, label="DEMO", note=lambda s: print("step", s, flush=True))
    print("done: project", facts["project_id"], "profit", facts["position"]["profit"]["forecast"]["profit"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
