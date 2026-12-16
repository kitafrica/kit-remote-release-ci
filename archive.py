"""Assemble a GitHub Release from the reviewed public distribution catalog."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

BASE = "https://remote.kit.africa/downloads/"
KEYS = {
    "2774746c222057c7": "3h0NZxW08E0PiK8LQ0Msz835mITy0tyXMSXiksGWVUs=",
    "fdd6dbc387104b7c": "CqGBG9Pg3uI56/jVz+TWTzVV1ioWn0dKK5s+fkpIj4U=",
}


def check_assets(version, current, assets):
    setup = f"Kit-Remote-Setup-{version}-x64.exe"
    installers = {setup, f"Kit-Remote-{version}-linux-x86_64.AppImage",
                  f"Kit-Remote-{version}-windows-x64.zip", f"kit-remote_{version}_amd64.deb"}
    names = installers | {"release-manifest.json", "release-manifest.json.sig", "SHA256SUMS",
                          "host-bundles.json", "host-bundles.json.sig", "latest.yml", "latest-linux.yml"}
    if version.startswith("service-") or version in {"1.2.0", "1.2.1"}:
        names = set()
    elif version == "1.1.0":
        names = {setup, setup + ".sha256"}
    check_locations(version, assets, names)
    if version != current:
        return
    feed = BASE + "updates/"
    manifest = signed_document(feed, "release-manifest.json", version, assets)
    signed_document(BASE + version + "/", "host-bundles.json", version, assets)
    if {f["name"] for f in manifest["files"]} != installers:
        raise ValueError("Unexpected signed installer set")
    for entry in manifest["files"]:
        item = assets[entry["name"]]
        if entry["sha256"] != item["sha256"] or entry["size"] != item["size"]:
            raise ValueError("Installer differs from signed feed")
    for name in ("latest.yml", "latest-linux.yml"):
        if hashlib.sha256(read(feed + name)).hexdigest() != assets[name]["sha256"]:
            raise ValueError("Production updater differs from catalog")


def read(url):
    return subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "3",
                           "--max-time", "45", "--max-filesize", "262144", url],
                          check=True, capture_output=True).stdout


def check_locations(version, assets, names):
    if set(assets) != names:
        raise ValueError("Unexpected distribution file set")
    for name, item in assets.items():
        if (item["url"] != BASE + version + "/" + name or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
                or not isinstance(item["size"], int) or item["size"] <= 0):
            raise ValueError("Invalid public distribution entry")


def signed_document(base, name, version, assets):
    data = read(base + name)
    signature = read(base + name + ".sig")
    for filename, content in ((name, data), (name + ".sig", signature)):
        if hashlib.sha256(content).hexdigest() != assets[filename]["sha256"]:
            raise ValueError("Production differs from catalog")
    document = json.loads(data)
    if (document["product"] != "kit-remote-desktop" or document["channel"] != "release"
            or document["version"] != version or document["keyId"] not in KEYS):
        raise ValueError("Unexpected production release identity")
    der = bytes.fromhex("302a300506032b6570032100") + base64.b64decode(KEYS[document["keyId"]])
    with tempfile.TemporaryDirectory() as directory:
        key, message, sig = (Path(directory, n) for n in ("key", "document", "signature"))
        key.write_bytes(der)
        message.write_bytes(data)
        sig.write_bytes(signature)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER",
                        "-inkey", str(key), "-in", str(message), "-sigfile", str(sig)], check=True)
    return document


def gh(*args, check=True):
    return subprocess.run(["gh", *args], text=True, capture_output=True, check=check)


def publish(*, check_only=False):
    catalog = json.loads(Path("catalog.json").read_text(encoding="utf-8"))
    version = os.environ["VERSION"]
    if not re.fullmatch(r"(?:service-)?[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid version")
    release = catalog["releases"][version]
    assets = release["assets"]
    tag = "service-v" + version.removeprefix("service-") if version.startswith("service-") else "v" + version
    expected = {a["name"]: ("sha256:" + a["sha256"], a["size"]) for a in assets}
    if len(expected) != len(assets):
        raise ValueError("Duplicate asset")
    current = catalog["current"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", current) or current not in catalog["releases"]:
        raise ValueError("Missing stable selection")
    if not version.startswith("service-") and tuple(map(int, version.split("."))) > tuple(map(int, current.split("."))):
        raise ValueError("Unqualified future version")
    by_name = {a["name"]: a for a in assets}
    check_assets(version, current, by_name)
    if check_only:
        return
    fields = "databaseId,isDraft,isPrerelease,body"
    existing = gh("release", "view", tag, "--json", fields, check=False)
    if existing.returncode:
        gh("release", "create", tag, "--draft", "--target", os.environ["GITHUB_SHA"],
           "--title", catalog["product"] + " " + version.replace("service-", "Service "), "--notes", release["notes"])
        existing = gh("release", "view", tag, "--json", fields)
    info = json.loads(existing.stdout)
    if info["isPrerelease"] != ("-beta." in version):
        raise ValueError("Unexpected release channel")
    api = "repos/" + os.environ["GITHUB_REPOSITORY"] + "/releases/" + str(info["databaseId"])

    def inventory():
        return {a["name"]: (a["digest"], a["size"]) for a in json.loads(gh("api", api + "/assets?per_page=100").stdout)}

    uploaded = inventory()
    if info["body"].replace("\r\n", "\n").strip() != release["notes"].strip():
        raise ValueError("Release notes differ")
    if any(expected.get(k) != v for k, v in uploaded.items()) or (not info["isDraft"] and uploaded != expected):
        raise ValueError("Existing release differs from catalog")
    if not info["isDraft"]:
        if version == current:
            latest = json.loads(gh("api", "repos/" + os.environ["GITHUB_REPOSITORY"] + "/releases/latest").stdout)
            if latest["tag_name"] != tag:
                raise ValueError("GitHub latest differs from production")
        return
    with tempfile.TemporaryDirectory() as directory:
        for asset in assets:
            name = asset["name"]
            if name in uploaded:
                continue
            path = Path(directory, name)
            subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "4",
                            "--max-time", "600", "--output", str(path), asset["url"]], check=True)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != asset["sha256"] or path.stat().st_size != asset["size"]:
                raise ValueError("Distribution digest or size differs for " + name)
            gh("release", "upload", tag, str(path))
            path.unlink()
    if inventory() != expected:
        raise ValueError("GitHub asset inventory differs from catalog")
    if version == current:
        check_assets(version, current, by_name)
    latest = "true" if version == current else "false"
    gh("release", "edit", tag, "--draft=false", "--latest=" + latest)


if __name__ == "__main__":
    try:
        publish(check_only=sys.argv[1:] == ["--check"])
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr or str(error))
