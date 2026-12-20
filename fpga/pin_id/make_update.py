#!/usr/bin/env python3
"""pin_id as an application image for the board's network update (/update), the way
tsemac_soc/make_images.py packs tsemac_soc's: Efinix's merger with the golden image at 0
and this one at 1 MB, the payload at 1 MB behind the 64 byte "TI60FPGA" header.

The header names the device "Ti60F225 tsemac_soc": the firmware (fpga_update.c) takes no
other. Run with Efinity's python environment (EFINITY_HOME set); build.sh update does.

Once uploaded the FPGA reloads into pin_id: no CPU, no network. pin_id never confirms itself,
so at the next power-up the golden image (tsemac_soc, network up) stays; then upload
tsemac_soc/images/application_update.bin to put the PSU application back."""
import os
import struct
import subprocess
import sys
import tempfile
import zlib

APPLICATION_ADDRESS = 0x100000
STATE_ADDRESS = 0x1ff000
HEADER_SIZE = 64

here = os.path.dirname(os.path.abspath(__file__))
golden = os.path.join(here, '../tsemac_soc/images/golden.hex')
image = os.path.join(here, 'outflow/pin_id.hex')
update = os.path.join(here, 'outflow/pin_id_update.bin')


def hex_bytes(path):
    with open(path) as f:
        return bytes(int(x, 16) for x in f.read().split())


for path in (golden, image):
    if not os.path.isfile(path):
        sys.exit(f'{path} missing')

merger = os.path.join(os.environ['EFINITY_HOME'], 'pgm', 'bin', 'multi_image_merger.py')
with tempfile.TemporaryDirectory() as tmp:
    combined = os.path.join(tmp, 'flash.hex')
    subprocess.run([sys.executable, merger, '-m', 'selectable_flash_image', '-t', 'internal',
                    '-ifile', golden, '-iaddr', '0x00000000',
                    '-ifile', image, '-iaddr', f'0x{APPLICATION_ADDRESS:08x}',
                    '-o', combined], check=True, stdout=subprocess.DEVNULL)
    flash = hex_bytes(combined)

payload = flash[APPLICATION_ADDRESS:].rstrip(b'\xff')
if len(payload) > STATE_ADDRESS - APPLICATION_ADDRESS:
    sys.exit(f'the image is {len(payload)} bytes, too large')
if not payload.startswith(b'Version: '):
    sys.exit('no bitstream at the application address of the combined image')

header = struct.pack('<8sIIIII', b'TI60FPGA', HEADER_SIZE, 1, APPLICATION_ADDRESS,
                     len(payload), zlib.crc32(payload))
header += b'Ti60F225 tsemac_soc'.ljust(HEADER_SIZE - len(header), b'\0')
with open(update, 'wb') as f:
    f.write(header + payload)
print(f'{update}: {len(payload)} bytes, CRC-32 {zlib.crc32(payload):08x}')
