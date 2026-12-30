#!/usr/bin/env python3
"""
Put a bare-metal program in front of Android's kernel in a boot image (header v2).

  chainboot.py <android-boot.img> <program.bin> <out.img> [payload.bin]

LK decompresses the kernel to 0x40080000 and enters it there. The new kernel is gzip of:
program.bin, padded to CHAIN_OFFSET, then Android's own (uncompressed) Image. The program runs
first and then moves the Image down to 0x40080000 and starts it (mtkloader/fbdiag.c). An optional
payload (mtkloader's "XNUP") follows the Image, 16-aligned. The program's own arm64 header gets
the Image's length in res2 (0x28), the payload's offset in res3 (0x30) and a covering image_size.
Everything else - header fields, cmdline, ramdisk, dtb - is copied from the Android image.
"""
import gzip
import hashlib
import struct
import sys

CHAIN_OFFSET = 0x40000
BOOT_PARTITION = 32 << 20
V2_HEADER_SIZE = 1660


def pad(b, n):
    return b + b'\0' * (-len(b) % n)


def main():
    src, prog_path, out = sys.argv[1:4]
    payload = open(sys.argv[4], 'rb').read() if len(sys.argv) > 4 else b''
    d = open(src, 'rb').read()
    if d[:8] != b'ANDROID!':
        raise SystemExit('not an Android boot image')
    if len(d) < V2_HEADER_SIZE:
        raise SystemExit('truncated Android v2 boot header')
    ksize, _, rsize, _, ssize, _, _, page, hver = struct.unpack_from('<9I', d, 8)
    if hver != 2:
        raise SystemExit(f'header v{hver}, expected 2')
    if not V2_HEADER_SIZE <= page <= len(d):
        raise SystemExit(f'invalid or incomplete header page ({page} bytes)')
    rdo_size = struct.unpack_from('<I', d, 1632)[0]
    dtb_size = struct.unpack_from('<I', d, 1648)[0]

    off = page

    def section(name, size):
        nonlocal off
        # Slicing silently accepts a short read. Only the data, not the last
        # section's alignment padding, has to be present in the source.
        part = d[off:off + size]
        if len(part) != size:
            raise SystemExit(f'truncated {name}: expected {size} bytes, got {len(part)}')
        off += (size + page - 1) // page * page
        return part

    kernel = section('kernel', ksize)
    ramdisk = section('ramdisk', rsize)
    second = section('second', ssize)
    rdo = section('recovery DTBO', rdo_size)
    dtb = section('DTB', dtb_size)

    image = gzip.decompress(kernel) if kernel[:2] == b'\x1f\x8b' else kernel
    if image[0x38:0x3c] != b'ARM\x64':
        raise SystemExit('Android kernel is not an arm64 Image')
    linux_image_size = struct.unpack_from('<Q', image, 0x10)[0]

    prog = bytearray(open(prog_path, 'rb').read())
    if prog[0x38:0x3c] != b'ARM\x64':
        raise SystemExit('program has no arm64 header')
    if len(prog) > CHAIN_OFFSET:
        raise SystemExit('program too large')
    payload_off = CHAIN_OFFSET + len(pad(image, 16)) if payload else 0
    total = max(CHAIN_OFFSET + linux_image_size, payload_off + len(payload))
    struct.pack_into('<Q', prog, 0x10, (total + 0xfffff) & ~0xfffff)
    struct.pack_into('<Q', prog, 0x28, len(image))
    struct.pack_into('<Q', prog, 0x30, payload_off)
    blob = bytes(prog) + b'\0' * (CHAIN_OFFSET - len(prog)) + image
    if payload:
        blob = pad(blob, 16) + payload
    new_kernel = gzip.compress(blob, 9, mtime=0)

    hdr = bytearray(d[:page])
    struct.pack_into('<I', hdr, 8, len(new_kernel))
    sha = hashlib.sha1()
    for part in (new_kernel, ramdisk, second, rdo, dtb):
        sha.update(part)
        sha.update(struct.pack('<I', len(part)))
    hdr[576:608] = pad(sha.digest(), 32)

    img = bytes(hdr) + pad(new_kernel, page) + pad(ramdisk, page) + pad(second, page) + pad(rdo, page) + pad(dtb, page)
    # The A32's boot partition is 32 MiB. Pad to it so a dd replaces the whole partition and its
    # hash matches the file; an image any larger is refused.
    if len(img) > BOOT_PARTITION:
        raise SystemExit(f'{out}: {len(img)} bytes, more than the {BOOT_PARTITION} of the boot partition '
                         f'({len(img) - BOOT_PARTITION} too many): the payload has to shrink')
    img += b'\0' * (BOOT_PARTITION - len(img))
    open(out, 'wb').write(img)
    print(f'{out}: {len(img)} bytes (program {len(prog)}, Image {len(image)}, payload {len(payload)}, kernel gz {len(new_kernel)})')


if __name__ == '__main__':
    main()
