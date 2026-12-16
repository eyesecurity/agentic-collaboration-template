"""Read-only, random-access reader for password-protected Velociraptor offline collections.

A password-protected Velociraptor offline collector writes an outer zip holding a single WinZip-AES-256 entry
`data.zip` (method 99, inner method "stored"). WinZip AES is AES-CTR with a little-endian
counter starting at 1, so any byte range of `data.zip` can be decrypted on its own. This
script exposes the decrypted `data.zip` as a seekable stream and opens it with `zipfile`,
so single members (result tables, uploaded files) can be read without decrypting or
copying the whole collection. Nothing is written next to the source.

No third-party Python packages: AES-ECB comes from OpenSSL's libcrypto via ctypes. Set
VR_LIBCRYPTO to the library path if it is not found automatically (Git for Windows:
`.../Git/ucrt64/bin/libcrypto-3-x64.dll`; macOS Homebrew: `/opt/homebrew/lib/libcrypto.dylib`).

Usage (run with `python3 -I`):
  velociraptor_aes_zip.py <outer.zip> <password> check            # password verifier only
  velociraptor_aes_zip.py <outer.zip> <password> list [prefix]    # size, csize, member
  velociraptor_aes_zip.py <outer.zip> <password> cat <member>     # member bytes to stdout
  velociraptor_aes_zip.py <outer.zip> <password> grep <member> <regex>  # stream lines

The AES-ZIP HMAC is not checked here; for a full integrity test use
`7z t -p<password> <outer.zip>` (reads everything, writes nothing). Velociraptor's Zip64
extra fields make 7-Zip report a harmless "Headers Error" warning.

LIMITS (read before running; the template's agents must):
Commands: `check`, `list [prefix]`, `cat <member>`, `grep <member> <regex>`.
- Expects the layout Velociraptor's offline collector writes: the outer zip's first
  entry is a single WinZip AES-256 `data.zip`. Anything else stops with `expected a
  WinZip AES-256 entry` or a zip error.
- Needs OpenSSL `libcrypto`; set `VR_LIBCRYPTO` to its path if it is not found.
- The AES HMAC of the outer entry is not checked. A full read of an inner member
  (`cat`, `grep` to the end) does check that member's CRC-32 and fails on a mismatch.
  For the whole collection run `7z t -p<password> <outer.zip>` (ignore 7-Zip's
  "Headers Error" warning about Velociraptor's Zip64 fields).
- The password is a command-line argument, so it lands in shell history and the process
  list. Use the case's agreed collection password only; never put it in a tracked file.
- `grep` regex is case-sensitive and prints matching lines only, with no line count.
"""
import ctypes
import ctypes.util
import glob
import hashlib
import io
import os
import re
import struct
import sys
import zipfile


def _load_libcrypto():
    cands = [os.environ.get("VR_LIBCRYPTO")]
    cands += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git", "ucrt64", "bin", "libcrypto-3*.dll"))
    cands += glob.glob(r"C:\Program Files\Git\mingw64\bin\libcrypto-3*.dll")
    cands += ["/opt/homebrew/lib/libcrypto.dylib", "/usr/local/lib/libcrypto.dylib", ctypes.util.find_library("crypto")]
    for c in cands:
        if not c:
            continue
        try:
            if os.name == "nt" and os.path.isabs(c):
                os.add_dll_directory(os.path.dirname(c))
            return ctypes.CDLL(c)
        except OSError:
            continue
    sys.exit("libcrypto not found; set VR_LIBCRYPTO")


_c = _load_libcrypto()
_c.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
_c.EVP_aes_256_ecb.restype = ctypes.c_void_p
_c.EVP_EncryptInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
_c.EVP_EncryptUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
_c.EVP_CIPHER_CTX_set_padding.argtypes = [ctypes.c_void_p, ctypes.c_int]


class _ECB:
    def __init__(self, key):
        self.ctx = _c.EVP_CIPHER_CTX_new()
        assert _c.EVP_EncryptInit_ex(self.ctx, _c.EVP_aes_256_ecb(), None, key, None) == 1
        _c.EVP_CIPHER_CTX_set_padding(self.ctx, 0)

    def enc(self, data):
        out = ctypes.create_string_buffer(len(data) + 32)
        n = ctypes.c_int(0)
        assert _c.EVP_EncryptUpdate(self.ctx, out, ctypes.byref(n), data, len(data)) == 1
        return out.raw[:n.value]


class AESStoredReader(io.RawIOBase):
    """Seekable plaintext view of a WinZip-AES CTR stream."""

    def __init__(self, f, start, length, key):
        self.f, self.start, self.length, self.pos = f, start, length, 0
        self.ecb = _ECB(key)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = {0: off, 1: self.pos + off, 2: self.length + off}[whence]
        return self.pos

    def readinto(self, b):
        # bounded per call: OpenSSL's EVP length is a C int, and huge central directories
        # (10M+ entries) are read in one request by zipfile
        n = min(len(b), self.length - self.pos, 64 << 20)
        if n <= 0:
            return 0
        first, last = self.pos // 16, (self.pos + n - 1) // 16
        ks = self.ecb.enc(b"".join(struct.pack("<QQ", i + 1, 0) for i in range(first, last + 1)))
        self.f.seek(self.start + self.pos)
        ct = self.f.read(n)
        o = self.pos - first * 16
        pt = (int.from_bytes(ct, "little") ^ int.from_bytes(ks[o:o + len(ct)], "little")).to_bytes(len(ct), "little")
        b[:len(pt)] = pt
        self.pos += len(pt)
        return len(pt)


def _header(outer):
    f = open(outer, "rb", buffering=0)
    h = f.read(30)
    if h[:4] != b"PK\x03\x04":
        raise ValueError("not a zip")
    nlen, xlen = struct.unpack("<HH", h[26:30])
    f.read(nlen)
    extra = f.read(xlen)
    i, strength = 0, None
    while i < len(extra):
        hid, sz = struct.unpack("<HH", extra[i:i + 4])
        if hid == 0x9901:
            strength = extra[i + 8]
        i += 4 + sz
    if strength != 3:
        raise ValueError("expected a WinZip AES-256 entry")
    data0 = 30 + nlen + xlen
    f.seek(data0)
    return f, data0, f.read(16), f.read(2)


def check(outer, password):
    f, _, salt, ver = _header(outer)
    f.close()
    return hashlib.pbkdf2_hmac("sha1", password.encode(), salt, 1000, 66)[64:] == ver


def open_inner(outer, password):
    f, data0, salt, ver = _header(outer)
    dk = hashlib.pbkdf2_hmac("sha1", password.encode(), salt, 1000, 66)
    if dk[64:] != ver:
        raise ValueError("bad password")
    info = zipfile.ZipFile(outer).infolist()[0]
    length = info.compress_size - 16 - 2 - 10  # salt, verifier, HMAC
    r = AESStoredReader(f, data0 + 18, length, dk[:32])
    return zipfile.ZipFile(io.BufferedReader(r, buffer_size=1 << 20))


def main():
    outer, pw, cmd = sys.argv[1:4]
    if cmd == "check":
        print("password OK" if check(outer, pw) else "password WRONG")
        return
    iz = open_inner(outer, pw)
    out = sys.stdout.buffer
    if cmd == "list":
        pre = sys.argv[4] if len(sys.argv) > 4 else ""
        for x in iz.infolist():
            if x.filename.startswith(pre):
                out.write(f"{x.file_size:>14} {x.compress_size:>14} {x.filename}\n".encode())
    elif cmd == "cat":
        with iz.open(sys.argv[4]) as m:
            for b in iter(lambda: m.read(1 << 20), b""):
                out.write(b)
    elif cmd == "grep":
        pat = re.compile(sys.argv[5].encode())
        with iz.open(sys.argv[4]) as m:
            for line in m:
                if pat.search(line):
                    out.write(line)
    else:
        sys.exit("unknown command")


if __name__ == "__main__":
    main()
