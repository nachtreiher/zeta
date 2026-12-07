"""Make a LINEZETA 1.5.2.0 APK that connects to a ZETA server.

usage: python client/patch_apk.py --host HOST [--cdn-port PORT] [--apk PATH] [--out PATH] [--build-tools DIR]

What the patcher changes in the original APK (everything else is copied byte for byte):
1. ServerList (Unity TextAsset "Text/ServerList"): the login, game and download addresses point to HOST.
   The game adds the ports itself: 8181 for login, 8182 for game. Only the download (CDN) port can change.
2. Assembly-CSharp.dll: the language-pack address "http://download.linezeta.com/live" points to HOST.
3. classes.dex: copied from the revival build. There, LINEZETAApp.SendGemStoneBuy sends the purchase result to
   the game directly instead of calling Google Play, so gem packs are free.
4. Language packs 00 to 06: the copyright text (ETC -> Copyright) gets two ZETA lines.
5. Signature: the old signature is removed; the APK is aligned and signed with zipalign and apksigner from the
   Android SDK build-tools, with a key made by keytool from the JDK.
"""
import hashlib
import os
import re
import struct
import zipfile


class PatchError(Exception):
    """A problem the user can fix (bad option, missing tool, wrong input file)."""


HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_APK = os.path.join(HERE, "LINEZETA_1.5.2.0.apk")
REVIVAL_DEX = os.path.join(HERE, "revival", "classes.dex")
ORIGINAL_SHA256 = "dbc26dd40d9732374aed2b8cda42f696a7b4515c0afa546b6eb34311b0ad5dc4"


# Files inside the APK
SERVERLIST = "assets/bin/Data/936daf01f54f7c841bedd1b6ece6d115"
LANGUAGE_PACKS = [
    "assets/bin/Data/" + name for name in (
        "a767b6b07655dda43a9f235d7ddb96b9",  # LangaugePack_00 (Korean)
        "e38a07f8e6690a945b04858db14941f2",  # LangaugePack_01 (English)
        "eb16dd63163db6346888c9f947eac5ed",  # LangaugePack_02 (Japanese)
        "ed28a98b4cce47d40ad6c2ac2c2ba796",  # LangaugePack_03 (Chinese)
        "e1374ee7e6bd2ad45972bdb53c5903ef",  # LangaugePack_04 (Chinese)
        "4380605dda9aeef44a7ec0036cf3f395",  # LangaugePack_05 (French)
        "b0a96d0e14f401747b7b386e16d5bfa1",  # LangaugePack_06 (Spanish)
    )
]
DLL = "assets/bin/Data/Managed/Assembly-CSharp.dll"

OLD_LANGUAGE_URL = "http://download.linezeta.com/live"
MAX_LANGUAGE_URL = len(OLD_LANGUAGE_URL)  # 33: the new address is written into the same place in the DLL

# Added to game string 512 (the copyright box). "\n" is written as the two characters "\" and "n",
# like the rest of the language pack.
ZETA_LINES = b"\\nZETA - A private server implementation for LINEZETA\\nhttps://github.com/nachtreiher/zeta\\n"


def base_url(host, cdn_port):
    """Return "http://HOST" or "http://HOST:PORT" for the download server, after checking HOST."""
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host or ""):
        raise PatchError(f"--host must be an IPv4 address or a domain name, without http:// or a port: {host!r}")
    url = f"http://{host}" if cdn_port == 80 else f"http://{host}:{cdn_port}"
    if len(url + "/live") > MAX_LANGUAGE_URL:
        raise PatchError(f"the address {url}/live has {len(url + '/live')} characters; "
                         f"the client allows at most {MAX_LANGUAGE_URL}. Use a shorter host name or an IP address.")
    return url


# Unity serialized file (format 9, Unity 4.6). Each file that we edit holds one TextAsset object.
#   header (big-endian): metadata size, file size (offset 4), format, data offset (offset 12)
#   object table: the byte size of the object is a little-endian uint32 at offset 52
#   object data at the data offset: m_Name, m_Script, m_PathName,
#   each a little-endian int32 length + bytes, padded with zeros to 4 bytes
FILE_SIZE_AT = 4
DATA_OFFSET_AT = 12
OBJECT_SIZE_AT = 52


def _read_field(data, pos):
    length, = struct.unpack_from("<I", data, pos)
    value = data[pos + 4:pos + 4 + length]
    end = pos + 4 + length
    return value, end + (-end) % 4


def _write_field(value):
    out = struct.pack("<I", len(value)) + value
    return out + b"\0" * ((-len(out)) % 4)


def _split_text_asset(asset):
    data_offset, = struct.unpack_from(">I", asset, DATA_OFFSET_AT)
    object_size, = struct.unpack_from("<I", asset, OBJECT_SIZE_AT)
    if object_size != len(asset) - data_offset:
        raise PatchError("unexpected Unity file layout (object size does not match the file)")
    name, pos = _read_field(asset, data_offset)
    script, pos = _read_field(asset, pos)
    path, pos = _read_field(asset, pos)
    return data_offset, name, script, path


def read_text_asset(asset):
    """Return the text (m_Script) of a Unity TextAsset file."""
    return _split_text_asset(asset)[2]


def write_text_asset(asset, text):
    """Return the TextAsset file with its text replaced, and its two size fields updated."""
    data_offset, name, _, path = _split_text_asset(asset)
    obj = _write_field(name) + _write_field(text) + _write_field(path)
    out = bytearray(asset[:data_offset] + obj)
    struct.pack_into(">I", out, FILE_SIZE_AT, len(out))
    struct.pack_into("<I", out, OBJECT_SIZE_AT, len(obj))
    return bytes(out)


def server_list(text, host, cdn_port):
    """Return the ServerList text with every row pointing to HOST. Rows: index, login, game, patch."""
    url = base_url(host, cdn_port)
    rows = text.split(b"\r\n")
    for i in range(1, len(rows)):
        if rows[i]:
            index = rows[i].split(b"\t")[0]
            rows[i] = b"\t".join([index, f"http://{host}".encode(), f"http://{host}".encode(),
                                  f"{url}/live/".encode()])
    return b"\r\n".join(rows)


def add_copyright(text):
    """Return a language pack with the ZETA lines at the end of game string 512."""
    lines = text.split(b"\n")
    found = [i for i, line in enumerate(lines) if line.startswith(b"512\t")]
    if len(found) != 1:
        raise PatchError("language pack: game string 512 not found exactly once")
    i = found[0]
    end = b"\r" if lines[i].endswith(b"\r") else b""
    lines[i] = lines[i][:len(lines[i]) - len(end)] + ZETA_LINES + end
    return b"\n".join(lines)


def patch_dll(dll, url):
    """Return the DLL with the language-pack address replaced by URL.

    .NET keeps string constants in the "#US" heap: a length byte (UTF-16 size + 1), the UTF-16 text, and one
    flag byte (0 for plain text). The code refers to an entry by its offset, so the other entries must not
    move: the new entry is written at the same place, and the rest of the old entry stays as unused bytes.
    """
    old = OLD_LANGUAGE_URL.encode("utf-16-le")
    old_entry = bytes([len(old) + 1]) + old + b"\x00"
    if dll.count(old_entry) != 1:
        raise PatchError("Assembly-CSharp.dll: the language-pack address was not found exactly once")
    new = url.encode("utf-16-le")
    if len(url) > MAX_LANGUAGE_URL:
        raise PatchError(f"language-pack address longer than {MAX_LANGUAGE_URL} characters: {url}")
    new_entry = bytes([len(new) + 1]) + new + b"\x00"
    at = dll.index(old_entry)
    return dll[:at] + new_entry + dll[at + len(new_entry):]


def check_input(apk_path):
    """Stop unless APK_PATH is the original LINEZETA 1.5.2.0 APK (not another version, not already patched)."""
    digest = hashlib.sha256()
    with open(apk_path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != ORIGINAL_SHA256:
        raise PatchError(f"{apk_path} is not the original LINEZETA 1.5.2.0 APK (SHA-256 does not match)")


def changed_files(apk, host, cdn_port):
    """Return {entry name: new bytes} for every file that the patcher changes in the APK."""
    url = base_url(host, cdn_port)
    serverlist = apk.read(SERVERLIST)
    changes = {
        SERVERLIST: write_text_asset(serverlist, server_list(read_text_asset(serverlist), host, cdn_port)),
        DLL: patch_dll(apk.read(DLL), url + "/live"),
    }
    for path in LANGUAGE_PACKS:
        pack = apk.read(path)
        changes[path] = write_text_asset(pack, add_copyright(read_text_asset(pack)))
    with open(REVIVAL_DEX, "rb") as f:
        changes["classes.dex"] = f.read()
    return changes


def write_unsigned(apk_path, out_path, changes):
    """Copy the APK to OUT_PATH with CHANGES applied and without the old signature (META-INF/).
    Each entry keeps its name, date and compression method."""
    with zipfile.ZipFile(apk_path) as src, zipfile.ZipFile(out_path, "w") as dst:
        for info in src.infolist():
            if info.filename.startswith("META-INF/"):
                continue
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.compress_type = info.compress_type
            new_info.external_attr = info.external_attr
            data = changes[info.filename] if info.filename in changes else src.read(info)
            dst.writestr(new_info, data)
