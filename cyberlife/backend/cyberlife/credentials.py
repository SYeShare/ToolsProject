"""Windows current-user DPAPI; never return plaintext via HTTP."""
import ctypes
from ctypes import wintypes
import os

class SecretError(Exception):
    pass

class Blob(ctypes.Structure):
    _fields_=[("cbData",wintypes.DWORD),("pbData",ctypes.POINTER(ctypes.c_ubyte))]

def _crypt(data,protect):
    if os.name!="nt":
        raise SecretError("Windows DPAPI unavailable")
    try:
        crypt=ctypes.WinDLL("crypt32",use_last_error=True)
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        fn=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
        fn.argtypes=[ctypes.POINTER(Blob),wintypes.LPCWSTR if protect else ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
        fn.restype=wintypes.BOOL
        kernel.LocalFree.argtypes=[ctypes.c_void_p]
        kernel.LocalFree.restype=ctypes.c_void_p
        buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
        src=Blob(len(data),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)))
        dst=Blob()
        try:
            if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):
                raise SecretError("DPAPI failed")
            return ctypes.string_at(dst.pbData,dst.cbData)
        finally:
            ctypes.memset(buf,0,len(data))
            if dst.pbData:
                ctypes.memset(dst.pbData,0,dst.cbData)
                kernel.LocalFree(dst.pbData)
    except SecretError:
        raise
    except Exception:
        raise SecretError("DPAPI failed") from None

def encrypt(value):
    return _crypt(value.encode("utf-8"),True)

def decrypt(value):
    try:
        return _crypt(value,False).decode("utf-8")
    except UnicodeError:
        raise SecretError("Invalid credential") from None
