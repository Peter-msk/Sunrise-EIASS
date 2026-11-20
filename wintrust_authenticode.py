# -*- coding: utf-8 -*-
"""Verify PE Authenticode using Windows wintrust/crypt32, without shell scripts.

For local self-signed publisher certificates, CERT_E_UNTRUSTEDROOT and
CERT_E_CHAINING are recorded as untrusted (not magically trusted) only after
WinVerifyTrust checked the signed subject and the signer cert was recovered.
Signature absence, tampering, expired certificates, and wrong publishers fail.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path

PUBLISHER = "Sunrise Group"

# Code returned by WinVerifyTrust is an HRESULT, even though the API returns LONG.
OK = 0x00000000
TRUST_E_NOSIGNATURE = 0x800B0100
TRUST_E_BAD_DIGEST = 0x80096010
TRUST_E_SUBJECT_NOT_TRUSTED = 0x800B0004
CERT_E_UNTRUSTEDROOT = 0x800B0109
CERT_E_CHAINING = 0x800B010A
CERT_E_UNTRUSTEDTESTROOT = 0x800B010D
UNTRUSTED_CHAIN_STATUSES = {CERT_E_UNTRUSTEDROOT, CERT_E_CHAINING, CERT_E_UNTRUSTEDTESTROOT, TRUST_E_SUBJECT_NOT_TRUSTED}


class AuthenticityError(RuntimeError):
    pass


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


# WINTRUST_ACTION_GENERIC_VERIFY_V2 from wintrust.h.
GENERIC_VERIFY_V2 = _GUID(
    0x00AAC56B, 0xCD44, 0x11D0,
    (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
)


class _WINTRUST_FILE_INFO(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD),
                ("pcwszFilePath", wintypes.LPCWSTR),
                ("hFile", wintypes.HANDLE),
                ("pgKnownSubject", ctypes.c_void_p)]


class _WINTRUST_DATA(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD),
                ("pPolicyCallbackData", ctypes.c_void_p),
                ("pSIPClientData", ctypes.c_void_p),
                ("dwUIChoice", wintypes.DWORD),
                ("fdwRevocationChecks", wintypes.DWORD),
                ("dwUnionChoice", wintypes.DWORD),
                ("pFile", ctypes.c_void_p),
                ("dwStateAction", wintypes.DWORD),
                ("hWVTStateData", wintypes.HANDLE),
                ("pwszURLReference", wintypes.LPCWSTR),
                ("dwProvFlags", wintypes.DWORD),
                ("dwUIContext", wintypes.DWORD),
                ("pSignatureSettings", ctypes.c_void_p)]


class _CRYPT_PROVIDER_CERT(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD), ("pCert", ctypes.c_void_p)]


def inspect_windows_signature(executable: Path, *, allow_unsigned: bool = False,
                              expected_thumbprint: str = "") -> dict[str, object]:
    """Verify the embedded signature, signer CN and optional certificate pin.

    Uses WinVerifyTrust for digest validation; WTHelper* for the signer chain;
    and crypt32 for the signer CN/SHA1. All are native Windows API calls.
    """
    if os.name != "nt":
        raise AuthenticityError("Authenticode verification is available on Windows only")
    executable = Path(executable).resolve()
    if not executable.is_file():
        raise AuthenticityError(f"Missing executable: {executable}")

    wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    verify = wintrust.WinVerifyTrust
    verify.argtypes = [wintypes.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(_WINTRUST_DATA)]
    verify.restype = ctypes.c_long

    # The signer certificate chain is available in WINTRUST_DATA.hWVTStateData
    # until WTD_STATEACTION_CLOSE. Do not return its pointers after close.
    get_provider = wintrust.WTHelperProvDataFromStateData
    get_provider.argtypes = [wintypes.HANDLE]
    get_provider.restype = ctypes.c_void_p
    get_signer = wintrust.WTHelperGetProvSignerFromChain
    get_signer.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    get_signer.restype = ctypes.c_void_p
    get_cert = wintrust.WTHelperGetProvCertFromChain
    get_cert.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    get_cert.restype = ctypes.c_void_p

    cert_name = crypt32.CertGetNameStringW
    cert_name.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                          ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
    cert_name.restype = wintypes.DWORD
    cert_property = crypt32.CertGetCertificateContextProperty
    cert_property.argtypes = [ctypes.c_void_p, wintypes.DWORD,
                              ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    cert_property.restype = wintypes.BOOL

    file_name = str(executable)
    file_info = _WINTRUST_FILE_INFO()
    file_info.cbStruct = ctypes.sizeof(file_info)
    file_info.pcwszFilePath = file_name
    data = _WINTRUST_DATA()
    data.cbStruct = ctypes.sizeof(data)
    data.dwUIChoice = 2                  # WTD_UI_NONE
    data.fdwRevocationChecks = 0         # WTD_REVOKE_NONE
    data.dwUnionChoice = 1               # WTD_CHOICE_FILE
    data.pFile = ctypes.cast(ctypes.pointer(file_info), ctypes.c_void_p)
    data.dwStateAction = 1               # WTD_STATEACTION_VERIFY
    data.dwProvFlags = 0x1000            # WTD_CACHE_ONLY_URL_RETRIEVAL
    code = int(verify(None, ctypes.byref(GENERIC_VERIFY_V2), ctypes.byref(data))) & 0xFFFFFFFF
    try:
        if code == TRUST_E_NOSIGNATURE:
            if allow_unsigned:
                return {"Status": "NotSigned", "StatusMessage": f"WinVerifyTrust 0x{code:08X}",
                        "Subject": "", "Thumbprint": "", "TimestampSubject": "",
                        "publisher_verified": False, "signature_present": False,
                        "trust_status_accepted": False, "timestamp_present": False}
            raise AuthenticityError("Unsigned executable (TRUST_E_NOSIGNATURE)")
        if code == TRUST_E_BAD_DIGEST:
            raise AuthenticityError("Authenticode hash mismatch (TRUST_E_BAD_DIGEST)")
        if code not in {OK, *UNTRUSTED_CHAIN_STATUSES}:
            raise AuthenticityError(f"WinVerifyTrust rejected signature: 0x{code:08X}")
        if not data.hWVTStateData:
            raise AuthenticityError("Signature verification did not return signer chain data")
        provider = get_provider(data.hWVTStateData)
        signer = get_signer(provider, 0, False, 0) if provider else None
        signed_cert = get_cert(signer, 0) if signer else None
        if not signed_cert:
            raise AuthenticityError("WinVerifyTrust signer certificate not available")
        cert_context = ctypes.cast(signed_cert, ctypes.POINTER(_CRYPT_PROVIDER_CERT)).contents.pCert
        if not cert_context:
            raise AuthenticityError("WinVerifyTrust returned empty signer certificate")

        # CERT_NAME_ATTR_TYPE (3), pTypePara = OID 2.5.4.3 (Common Name).
        common_name_oid = ctypes.c_char_p(b"2.5.4.3")
        oid_pointer = ctypes.cast(common_name_oid, ctypes.c_void_p)
        required_chars = cert_name(cert_context, 3, 0, oid_pointer, None, 0)
        if not required_chars:
            raise AuthenticityError("Signer Common Name is unavailable")
        name_buffer = ctypes.create_unicode_buffer(required_chars)
        if not cert_name(cert_context, 3, 0, oid_pointer, name_buffer, required_chars):
            raise AuthenticityError("Cannot read signer Common Name")
        name = name_buffer.value.strip()
        if name.casefold() != PUBLISHER.casefold():
            raise AuthenticityError(f"Unexpected signer certificate Common Name: {name}")

        # CERT_SHA1_HASH_PROP_ID (3), standard certificate thumbprint.
        length = wintypes.DWORD(0)
        if not cert_property(cert_context, 3, None, ctypes.byref(length)) or not length.value:
            raise AuthenticityError("Cannot read signer thumbprint length")
        sha1 = ctypes.create_string_buffer(length.value)
        if not cert_property(cert_context, 3, sha1, ctypes.byref(length)):
            raise AuthenticityError("Cannot read signer thumbprint")
        thumbprint = sha1.raw[:length.value].hex().upper()
        if not thumbprint:
            raise AuthenticityError("Empty signer thumbprint")
        if expected_thumbprint and thumbprint.casefold() != expected_thumbprint.replace(" ", "").casefold():
            raise AuthenticityError("Signer certificate does not match required SHA-1 pin")
        status = "Valid" if code == OK else "NotTrusted"
        return {"Status": status, "StatusMessage": f"WinVerifyTrust 0x{code:08X}",
                "Subject": f"CN={name}", "Thumbprint": thumbprint,
                "TimestampSubject": "",  # Timestamp identity not asserted by this check.
                "publisher_verified": True, "publisher_name_matches": True,
                "certificate_chain_trusted": code == OK, "signature_present": True,
                "trust_status_accepted": True, "timestamp_present": False,
                "trust_code": f"0x{code:08X}"}
    finally:
        if data.hWVTStateData:
            data.dwStateAction = 2       # WTD_STATEACTION_CLOSE
            verify(None, ctypes.byref(GENERIC_VERIFY_V2), ctypes.byref(data))
