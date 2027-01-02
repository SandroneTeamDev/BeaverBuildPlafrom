#!/usr/bin/env python3
# Verify an Android boot v4 image: header version, cmdline, sizes, kernel payload sha256.
import argparse, hashlib, struct, sys
PAGE=4096
def align_up(v,b): return (v+b-1)//b*b
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--boot', required=True)
    ap.add_argument('--kernel', default=None, help='expected Image.gz to compare payload sha256')
    args=ap.parse_args()
    b=open(args.boot,'rb').read()
    if len(b)<1584: print('too small'); return 1
    magic,ksz,rsz,osver,hsz=struct.unpack_from('<8sIIII',b,0)
    hver=struct.unpack_from('<I',b,40)[0]
    cmd=b[44:44+1536].split(b'\x00')[0].decode('utf-8','replace')
    sig=struct.unpack_from('<I',b,1580)[0]
    k_off=align_up(hsz,PAGE)
    kernel=b[k_off:k_off+ksz]
    r_off=k_off+align_up(ksz,PAGE)
    ramdisk=b[r_off:r_off+rsz]
    print('boot image:', args.boot)
    print('  file_size=%d magic=%r header_version=%d header_size=%d os_version=0x%x' % (len(b), magic, hver, hsz, osver))
    print('  kernel_size=%d kernel_sha256=%s' % (ksz, hashlib.sha256(kernel).hexdigest()))
    print('  ramdisk_size=%d ramdisk_sha256=%s' % (rsz, hashlib.sha256(ramdisk).hexdigest()))
    print('  signature_size=%d cmdline=%r' % (sig, cmd))
    ok=True
    if magic!=b'ANDROID!': print('FAIL magic'); ok=False
    if hver!=4: print('FAIL header_version != 4'); ok=False
    if hsz!=1584: print('WARN header_size != 1584')
    if len(b)>67108864: print('FAIL size > 64M'); ok=False
    if sig!=0: print('WARN signature_size != 0')
    if args.kernel:
        exp=open(args.kernel,'rb').read()
        esha=hashlib.sha256(exp).hexdigest()
        match=(hashlib.sha256(kernel).hexdigest()==esha)
        print('  expected_kernel_sha256=%s match=%s' % (esha, match))
        if not match: print('FAIL kernel payload sha256 mismatch'); ok=False
    print('RESULT:', 'PASS' if ok else 'FAIL')
    return 0 if ok else 1
if __name__=='__main__': sys.exit(main())