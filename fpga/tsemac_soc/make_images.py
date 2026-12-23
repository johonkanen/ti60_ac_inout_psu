#!/usr/bin/env python3
"""The flash images of the remote update scheme (remote_update/remote_update.vhd), from
images/golden.hex and images/application.hex (build.sh golden, build.sh):

  images/flash.hex                 both, combined by Efinix's merger as a remote update
                                   (internal reconfiguration) image: the golden image at 0,
                                   the application image at 1 MB, and the board's record of
                                   that image (untried) at 0x1ff000 (the firmware's
                                   fpga_update.c). For flash.sh, over JTAG, once.
  images/application_update.bin    the application image as it is in that flash image (its
                                   header holds the image addresses), behind a header of our
                                   own, for the board's /update (the web page's Update).

The update header, little endian: "TI60FPGA", header size (64), role (1, application),
flash address, payload size, payload CRC-32, then the device and project, NUL padded.
  images/golden_update.bin         the golden image the same way (role 0, its commit in the header's
                                   word at 56), made only when it was built without uncommitted
                                   changes: the board runs it on trial from the application
                                   partition before it may replace the one at 0 (fpga_update.h).

The board takes only these, never a bare bitstream."""
import os
import re
import struct
import subprocess
import sys
import zlib

APPLICATION_ADDRESS = 0x100000
STATE_ADDRESS = 0x1ff000            # a sector after it for the board's record of the image
APPLICATION_MAX = STATE_ADDRESS - APPLICATION_ADDRESS
HEADER_SIZE = 64

here = os.path.dirname(os.path.abspath(__file__))
images = os.path.join(here, 'images')


def hex_bytes(path):
    with open(path) as f:
        return bytes(int(x, 16) for x in f.read().split())


def update_file(name, role, payload, build=0):
    header = struct.pack('<8sIIIII', b'TI60FPGA', HEADER_SIZE, role, APPLICATION_ADDRESS,
                         len(payload), zlib.crc32(payload))
    header += b'Ti60F225 tsemac_soc'.ljust(56 - len(header), b'\0')
    header += struct.pack('<II', build, 0)
    path = os.path.join(images, name)
    with open(path, 'wb') as f:
        f.write(header + payload)
    print(f'{path}: {len(payload)} bytes, CRC-32 {zlib.crc32(payload):08x}')


def golden_build():
    """the commit the golden image was built from (build.sh's role package), 0 with changes"""
    with open(os.path.join(here, 'image_role_pkg_golden.vhd')) as f:
        text = f.read()
    commit = int(re.search(r'image_git_hash *: natural := 16#([0-9a-fA-F]+)#', text).group(1), 16)
    return 0 if re.search(r'image_git_dirty *: natural := 1', text) else commit


def main():
    golden = os.path.join(images, 'golden.hex')
    application = os.path.join(images, 'application.hex')
    for path in (golden, application):
        if not os.path.isfile(path):
            sys.exit(f'{path} missing: ./build.sh golden and ./build.sh')
    golden_size = len(hex_bytes(golden))
    if golden_size > APPLICATION_ADDRESS:
        sys.exit(f'the golden image is {golden_size} bytes, more than fits before 0x{APPLICATION_ADDRESS:x}')

    combined = os.path.join(images, 'flash.hex')
    merger = os.path.join(os.environ['EFINITY_HOME'], 'pgm', 'bin', 'multi_image_merger.py')
    subprocess.run([sys.executable, merger, '-m', 'selectable_flash_image', '-t', 'internal',
                    '-ifile', golden, '-iaddr', '0x00000000',
                    '-ifile', application, '-iaddr', f'0x{APPLICATION_ADDRESS:08x}',
                    '-o', combined], check=True, stdout=subprocess.DEVNULL)
    flash = hex_bytes(combined)
    payload = flash[APPLICATION_ADDRESS:].rstrip(b'\xff')
    if len(payload) > APPLICATION_MAX:
        sys.exit(f'the application image is {len(payload)} bytes, more than {APPLICATION_MAX}')
    if not payload.startswith(b'Version: '):
        sys.exit('no bitstream at the application address of the combined image')

    golden_payload = flash[:golden_size]
    # the state record of fpga_update.c: magic, version, size, CRC-32, sequence, header CRC,
    # two reserved words; the tried, confirmed and failed words stay all ones
    record = struct.pack('<IIIII', 0x53475046, 1, len(payload), zlib.crc32(payload), 1)
    record += struct.pack('<I', zlib.crc32(record))
    flash = flash[:APPLICATION_ADDRESS] + payload
    flash = flash.ljust(STATE_ADDRESS, b'\xff') + record.ljust(0x1000, b'\xff')
    with open(combined, 'w', newline='\n') as f:
        f.write(''.join(f'{b:02X}\n' for b in flash))

    print(f'{combined}: golden {golden_size} bytes at 0, application at 0x{APPLICATION_ADDRESS:x}')
    update_file('application_update.bin', 1, payload)
    build = golden_build()
    if build and golden_size <= APPLICATION_MAX:
        update_file('golden_update.bin', 0, golden_payload, build)
    else:
        stale = os.path.join(images, 'golden_update.bin')
        if os.path.exists(stale):
            os.remove(stale)
        print('no golden_update.bin: ' + ('it is too large' if build else 'built with uncommitted changes'))


if __name__ == '__main__':
    main()
