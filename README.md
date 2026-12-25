# Resurrecting a Synology DS1512+ with a USB enumeration firmware workaround

**Technical case study and reproducible recovery guide | 23 December 2026**

**Status:** Successful repair on one DS1512+. Public technical case study and recovery workaround; not a universal BLOD fix. After repairing the firmware on my NAS, I was able to boot DSM and access its storage again. I've included the exact archived final source changes, checkout commit and submodule manifest. I've deliberately excluded the deployed EFI binaries and machine-specific firmware images. The source patch was validated against upstream blobs; no new hardware experiment or full rebuild was performed for this draft.

## Contents

1. [Summary and scope](#summary-and-scope)
2. [Safety and required equipment](#safety-and-required-equipment)
3. [Initial diagnosis and recovery media](#initial-diagnosis-and-recovery-media)
4. [USB controller investigation](#usb-controller-investigation)
5. [Experiment matrix](#experiment-matrix)
6. [EDK II changes and build](#edk-ii-changes-and-build)
7. [Reversible UEFI-shell testing](#reversible-uefi-shell-testing)
8. [Firmware extraction and reconstruction](#firmware-extraction-and-reconstruction)
9. [SPI read, verification and restricted programming](#spi-read-verification-and-restricted-programming)
10. [Post-flash acceptance and restoration](#post-flash-acceptance-and-restoration)
11. [Root cause and remaining uncertainties](#root-cause-and-remaining-uncertainties)
12. [Recovery archive and DOM replacement](#recovery-archive-and-dom-replacement)
13. [References and evidence limits](#references-and-evidence-limits)

## Summary and scope

My NAS presented a blinking blue power LED (BLOD) and failed to boot normally after an automatic DSM update and reboot. Rather than assuming the motherboard was dead, I investigated POST, firmware enumeration, USB transport, boot media and the DSM/RAID layers separately.

Here's what I found:

- I could reach the UEFI shell and boot a temporary Linux system via SATA.
- I was able to recover the internal USB disk-on-module (DOM) with ddrescue. Earlier DSM logs nevertheless show intermittent boot-device I/O errors.
- I found that a known-good external USB 2.0 flash drive could enumerate at high speed in Linux and after hotplugging in a replacement UEFI USB bus driver, but was not reliably detected on initial firmware enumeration.
- Forcing an initial root-hub scan got me as far as the failing reset path. A replacement EHCI DXE driver with extra reset timing delays, together with the forced scan, made an already-inserted device enumerate and present both FAT boot partitions.
- I inserted the same two replacement DXE modules into a copy of the running BIOS region. I performed a bounded SPI write, verified it successfully, and subsequently booted DSM.

My repair does **not** prove that the original DOM is fully healthy, that oscillator degradation occurred, or that a DSM update rewrote the BIOS. Nor does it establish that all Synology models suffering BLOD have the same issue.

### My hardware and environment

| Component | Observed or recorded |
|---|---|
| NAS | Synology DS1512+ (Cedarview generation) |
| CPU | Intel Atom D2701, as recorded in my recovery archive README; verify your own board |
| Southbridge | Intel ICH10R, identified by flashrom |
| SPI flash | Micron/Numonyx/ST N25Q032..3E, 4 MiB |
| BIOS region | 2 MiB at SPI offsets 0x00011000–0x00210fff inclusive |
| Serial console | 115200 baud, 8 data bits, no parity, 1 stop bit |
| Firmware USB host drivers | Two native EHCI controllers; no UHCI DXE driver in native driver list/extracted firmware |
| Test storage | Kingston DataTraveler 100 G2 external USB flash drive, high-speed USB 2.0 |
| Rescue system | Alpine Linux x86_64 on temporary SATA disk; Linux 7.3.9-0-lts in captured logs |
| Build host | Debian; EDK II stable202411 (0f3867f), X64 / GCC5 |
| Firmware editing | UEFIExtract A71 (Debian package 0.28.0+A71-1), UEFIReplace 0.28.0 |
| Flash programmer | flashrom v1.8.0, internal programmer |

All example device names, network addresses and machine identifiers are generic. The numerical MMIO/I/O and flash offsets below are historical observations from my board, **not portable constants**.

## Safety and required equipment

> **WARNING: This is advanced firmware recovery, not routine DSM maintenance. A wrong binary, flash layout, interrupted erase, or incompatible firmware module can render the board unable to POST. A software backup does not restore a machine that cannot execute recovery software. Obtain an appropriate external SPI programmer and confirm a recovery method before writing firmware; I completed this repair without one, which was a risk, not a recommended practice.**

- Shut down, unplug mains power, label and photograph every drive bay, and remove/disconnect all production disks before experimenting. Work with a temporary SATA disk.
- Preserve the original DOM and original SPI dumps without modification. Keep an independent backup of important data. Firmware recovery is not a RAID/data-recovery procedure.
- Use ESD precautions; verify serial header GND/TX/RX and signaling voltage with board-specific evidence. Do not connect a PC RS-232 voltage-level cable directly to a TTL header; do not connect adapter power to an unverified pin. Do not connect or solder on a powered board.
- Obtain stable power (preferably UPS-backed) for the actual flash. Do not disable protections with force flags or use an image from another NAS.
- Never operate on a production volume to prepare rescue media. Device paths change across boots.
- Test rebuilt EFI drivers in RAM first. Do not transfer a generic full flash image between boards; it can contain unique MAC, configuration and NVRAM data.

## Initial diagnosis and recovery media

### 1. Capture the failure on serial

The DS1512+ has board-level serial diagnostics. I connected an FT232 USB-to-TTL adapter to the appropriate UART after identifying the pins; I did not retain the actual measured pin assignment and voltage in my notes. I ultimately used 115200 8N1 with no flow control. Earlier 7E1 settings, marginal contact and serial paste issues caused misleading behavior.

Example on a Linux workstation after confirming the correct adapter and wiring:

```bash
ls -l /dev/serial/by-id/
# Replace ttyUSB0 with the correct adapter. Do not assume it.
picocom --baud 115200 --databits 8 --parity n --stopbits 1 --flow n /dev/ttyUSB0
```

Log the exact output from power-on. A blinking LED with an accessible shell is a different failure class from no POST or no UART output. During my investigation, keyboard/USB access was unreliable until I removed the DOM; the serial console made further diagnosis possible.

Useful shell commands:

```text
drivers
devices
map -r
pci
```

The native firmware listed `EhciDxe`, `UsbBusDxe`, `UsbMassStorageDxe`, SATA/AHCI, filesystem and serial drivers. It did not list a native `UhciDxe`. Controller handles in my session were 7E and 8C (EHCI), 89–8B (UHCI), and 56/57 for native EHCI/USB bus drivers. These are transient shell handles, potentially different every boot.

### 2. Preserve the boot DOM

My original DOM was approximately 128 MB; my recovery kit contained its ~123 MiB image and ddrescue map. I compared the original image and partition checksums with the device. I had introduced a first-partition change myself during recovery attempts, so that was not evidence that the update damaged the partition. The second partition matched in the recorded comparison. I've intentionally omitted the partial checksum fragments.

Recommended imaging procedure on a separate Linux host, with the original DOM attached through a verified power/data adapter or dedicated interface. These are safe illustrative commands, not a verbatim transcript of the initial imaging command.

```bash
lsblk -o NAME,PATH,SIZE,MODEL,TRAN,FSTYPE,MOUNTPOINTS
# Select the positively identified DOM, not your OS or NAS data disk.
DOM=/dev/disk/by-id/REPLACE_WITH_VERIFIED_DOM
sudo blockdev --getsize64 "$DOM"
# Unmount all of its mounted partitions first; use a read-only source.
sudo blockdev --setro "$DOM"
sudo ddrescue -n "$DOM" synology-dom.img synology-dom.map
# Optional retry pass if needed; retain the map. Stop if hardware worsens.
sudo ddrescue -d -r3 "$DOM" synology-dom.img synology-dom.map
sha256sum synology-dom.img > dom.sha256
chmod a-w synology-dom.img
sudo losetup --find --show --read-only --partscan synology-dom.img
# Use the returned loop device and mount its partitions read-only.
```

A successful ddrescue read proves that sectors were readable at that moment; it does not rule out controller/transport intermittency or future retention errors.

Observed boot partitions in the working external clone:

| Partition | Relevant files |
|---|---|
| First FAT | `EFI/boot/SynoBootLoader.efi`, bootloader config, `rd.gz`, `zImage`, `startup.nsh`, `FvUpdateSpi.efi`, `GRUB_VER` |
| Second FAT | `rd.gz`, `zImage`, `vender`, `checksum.syno`, `grub_cksum.syno`, `DONE.fd`, `Sone.9` |

File roles: the bootloader, kernel and initramfs are relevant to boot; `vender` may contain board-specific identifiers. The purpose of `Sone.9` was not established. Do not distribute any of these proprietary/device-specific files. Do not execute `FvUpdateSpi.efi` simply because it exists.

### 3. Establish an independent SATA rescue system

I prepared a temporary FAT32 SATA boot disk with Alpine Linux files and a compatible EFI loader. `bootia32.efi` was present on that rescue medium; the exact bootloader setup and EFI architecture of each boot artifact need to be verified rather than inferred from the kernel architecture. I built the EDK II replacement drivers for X64 and successfully loaded them in the shell.

I used the following Alpine GRUB kernel command line:

```text
modules=loop,squashfs,sd-mod,usb-storage,ahci console=ttyS0,115200n8 loglevel=7 module_blacklist=gma500_gfx iomem=relaxed
```

`module_blacklist=gma500_gfx` avoided a graphics-driver-related problem encountered in rescue; `iomem=relaxed` was needed later for internal flashrom MMIO access. Remove the latter after the rescue session; it relaxes a kernel access restriction. Neither kernel option repairs firmware USB enumeration.

On my system, a working shell mapping for the SATA disk looked like `fs0:`, path `PciRoot(0x0)/Pci(0x1F,0x2)/Sata(...)/HD(...)`. A shell mapping for an external USB clone appeared through `Pci(0x1D,0x7)/USB(0x1,0x0)` and contained `fs1:` and `fs2:`.

Copy drivers to the temporary rescue FAT partition while Linux is up. Confirm its actual mountpoint and filesystem; example only:

```bash
mount -o remount,rw /media/sda1
# Copy from a trusted local source, or use your own isolated HTTP server.
wget http://BUILD_HOST:8000/EhciDxeReset10ms.efi -O /media/sda1/EhciDxeReset10ms.efi
# Confirm size and SHA-256 against the build host; then:
sync
mount -o remount,ro /media/sda1
```

On the build host, a temporary transfer server can be run with `python3 -m http.server 8000 --bind BUILD_HOST_IP` from a directory containing **only** the intended files. Stop it after use. Serial paste sometimes dropped/duplicated characters, including the `iomem=relaxed` argument. Check commands before running and confirm `cat /proc/cmdline` after boot.

## USB controller investigation

### 4. Compare Linux and pre-OS USB behavior

In the Linux rescue environment, I saw the external Kingston device recognized through EHCI:

```text
usb 1-4: new high-speed USB device number 2 using ehci-pci
usb 1-4: Product: DT 100 G2
usb-storage 1-4:1.0: USB Mass Storage device detected
sdb: sdb1 sdb2
```

This establishes that at least one external USB path can work with an independent software stack. A useful Linux baseline:

```bash
lspci -nnk | grep -iA3 usb
lsusb
lsusb -t
dmesg | grep -iE 'usb|ehci|uhci|synoboot|I/O error'
lsblk -o NAME,SIZE,TRAN,FSTYPE,MOUNTPOINTS
```

I observed the aging DOM negotiating full speed (12 Mb/s) rather than high speed (480 Mb/s). I no longer have the exact original DOM negotiation log in the available records, so treat this as my reported observation, not an independently reproduced measurement.

### 5. EHCI operational registers

I used the shell's `mm` command for **read-only** diagnosis. Discover actual PCI BAR/capability length first. On my unit the relevant EHCI MMIO registers were USBCMD at 0x40521020, USBSTS at 0x40521024, CONFIGFLAG at 0x40521060 and PORTSC1–6 at 0x40521064–0x40521078. Capability length was 32 bytes. Example captured reads:

```text
mm 40521020 -w 4 -MMIO -n
mm 40521024 -w 4 -MMIO -n
mm 40521060 -w 4 -MMIO -n
mm 40521064 -w 4 -MMIO -n
mm 40521068 -w 4 -MMIO -n
mm 4052106C -w 4 -MMIO -n
mm 40521070 -w 4 -MMIO -n
mm 40521074 -w 4 -MMIO -n
mm 40521078 -w 4 -MMIO -n
```

Do not blindly write to these addresses. PORTSC contains write-one-to-clear change bits, and control writes can disrupt active transactions or route ports to another controller. If the shell does not support these flags, inspect its `help mm` syntax.

Relevant PORTSC bits per EHCI specification and EDK II's `EhciReg.h`: bit 0 connected, bit 1 connect change, bit 2 enabled, bit 3 enable change, bit 8 reset, bits 10–11 line status, bit 12 power, bit 13 owner.

| Captured value (hex) | Meaning |
|---|---|
| `00001000` | Powered, no connection reported |
| `00001803` | Powered, connection and connection change, J line state |
| `00001103` | Powered, reset asserted, connected and connection change |
| `00003000` | Powered, ownership routed to companion, no EHCI connection |
| `00001005` | Powered, connected and enabled by EHCI |

I observed USBCMD `00080031` and USBSTS `0000c00c` in a failed trial. Do not interpret that snapshot as a unique diagnosis of a clock or PHY fault.

### 6. UHCI instrumentation and failed transfer

I investigated the absence of a built-in UHCI DXE driver by loading a replacement `UhciDxeInstrumented.efi` built from EDK II. The relevant source files were:

- `MdeModulePkg/Bus/Pci/UhciDxe/UhciSched.c` (`UhciInitFrameList`, `UhciExecuteTransfer`)
- `UhciReg.c` (`UhciSetFrameListBaseAddr`, `UhciAckAllInterrupt`, `UhciStopHc`)
- `Uhci.c` (`Uhci2Reset`, `Uhci2SetState`, root port features)

`UhciInitFrameList` allocates a 4096-byte common buffer, maps it for bus-master DMA, and programs its 4 KiB aligned address via BAR index 4, offset 8. I instrumented the host and mapped address, mapping length and readback after the 32-bit I/O write. I observed equal, page-aligned addresses, 4096 bytes mapped, and a write followed immediately by matching readback. Later shell reads of apparent FLBASEADD addresses returned changing low offsets, so the validity of that later read interpretation remained unresolved; do not conclude that actual frame base changes every frame or that DMA mapping was conclusively sound.

Example source inspection:

```bash
grep -RnE 'FrameList|FrameBase|FLBASEADD' MdeModulePkg/Bus/Pci/UhciDxe/
sed -n '1,200p' MdeModulePkg/Bus/Pci/UhciDxe/UhciSched.c
sed -n '195,255p' MdeModulePkg/Bus/Pci/UhciDxe/UhciReg.c
grep -Rn 'PcdTurnOffUsbLegacySupport' MdeModulePkg/ MdePkg/
```

Example historical I/O reads on the first two companions:

```text
mm 4080 -w 2 -IO -n
mm 4082 -w 2 -IO -n
mm 4086 -w 2 -IO -n
mm 4088 -w 4 -IO -n
mm 4090 -w 2 -IO -n
mm 4092 -w 2 -IO -n
mm 4060 -w 2 -IO -n
mm 4062 -w 2 -IO -n
mm 4066 -w 2 -IO -n
mm 4068 -w 4 -IO -n
```

USBCMD was `0081` when running, USBSTS `0022` on a failed transfer (halted/error indication), then `0002` after recovery. FRNUM changed during a 100 ms stall, so the controller was executing frames at least some of the time. UHCI ports read `0095` (connected/enabled) and `0080` (no device reported).

My legacy emulation PCI register reads at offset C0 yielded `2000` for PCI 00:1d.0–.2. EDK II's default `PcdTurnOffUsbLegacySupport` was FALSE; its optional helper writes zero to the USB emulation register. I investigated this, but did not establish it as the fix.

My transfer dumps repeatedly showed an address-zero endpoint-zero control transaction with its SETUP TD failing:

```text
UhciExecuteTransfer: execution failed with result 60
SETUP TD: PidCode=0x2D DevAddr=0 EndPoint=0 DataToggle=0
          Status=0x45 ErrorCount=0 ActualLen=7 MaxPacketLen=7
Following IN TD: Status=0x80 ErrorCount=3 (still active)
```

According to the captured EDK II status-checking code, a stalled TD with exhausted error count maps to timeout; the CRC/timeout and bit-stuff indicators are checked separately. `0x45` includes halted/stalled, CRC/timeout and bit-stuff flags; `0x60` is the printed result bitmask (hex, not decimal), consistent with timeout and bit-stuff error in this implementation. The controller also occasionally halted and was restarted by `UhciAckAllInterrupt`. I observed a forced enumeration reach SET_ADDRESS but fail. I did not achieve a successful UHCI repair, and **I did not insert UHCI into the final SPI image**.

To reproduce the UHCI diagnostic instrumentation only, add a DEBUG print after successful common-buffer mapping and an immediate `EfiPciIoWidthUint32` readback following the frame-list base write. Keep that patch separate from the final EHCI solution.

### 7. Inspect USB root-hub enumeration

```bash
grep -nE 'UsbEnumeratePort|UsbEnumerateNewDev|USB_PORT_STAT_C_CONNECTION|USB_PORT_STAT_C_ENABLE' MdeModulePkg/Bus/Usb/UsbBusDxe/UsbEnumer.c
sed -n '890,1100p' MdeModulePkg/Bus/Usb/UsbBusDxe/UsbEnumer.c
sed -n '930,1008p' MdeModulePkg/Bus/Usb/UsbBusDxe/UsbHub.c
sed -n '1139,1255p' MdeModulePkg/Bus/Usb/UsbBusDxe/UsbHub.c
grep -RnE '#define USB_(SET|CLR)_ROOT_PORT_RESET_STALL' MdeModulePkg/Bus/Usb/UsbBusDxe/
```

The EDK II root hub sets up a periodic timer and signals its enumeration event immediately. The normal `UsbEnumeratePort` returns without enumerating when no qualifying change bits are present. When I detached and rebound a bus driver with an inserted flash drive, a powered/connected/enabled port could have **zero change bits**. No filesystem mapping appeared until a physical unplug/replug generated a connect-change event. I reproduced this with a debug USB bus driver and the original EHCI driver.

The root-port reset routine normally waits 50 ms during reset, then 20 ms after clearing the reset bit. It checks port status and, when an EHCI port is not enabled after reset, hands it to a companion controller. Thus a forced scan can still fail if reset/handoff timing is wrong.

## Experiment matrix

| Experiment | Observation | Conclusion |
|---|---|---|
| Native BIOS and existing DOM | BLOD / missing normal boot; serial still accessible | Not necessarily a dead motherboard |
| Alternate SATA/Alpine boot | Linux runs, external USB storage enumerates at high speed | Independent control path available |
| UHCI driver + DMA instrumentation | Valid immediate FLBASE write/read, repeated TD errors, SET_ADDRESS failure | No successful UHCI fix; raw cause unresolved |
| Forced initial scan, full/low-speed hubs only | UHCI port with connection and no change was visited but SET_ADDRESS failed | A scan alone does not solve USB transfer errors |
| Debug USB bus driver with external hotplug | High speed; address 1, EP0 64, one configuration, two endpoints; fs1/fs2 | High-speed path works under specific conditions |
| Detach/rebind USB bus without hotplug | Existing device not remapped | Missing/consumed change event is significant |
| Forced scan for all root hubs with stock or unmodified debug EHCI | Port 1 status 0503/change 0000; reset not enabled; companion handover, EFI_NOT_FOUND | Forced scan alone insufficient |
| EHCI port-reset/handover logging plus forced scan | Initially intermittent, subsequently successful repeatedly; PORTSC 00001005 | A timing perturbation appeared helpful |
| EHCI six 10 ms stalls (assert, deassert, handover), forced scan | Device configured and mapped with no physical replug | Delay replacing logging reproduces helpful effect |
| EHCI four 10 ms stalls (assert/deassert only), forced scan | Device configured, mapped, PORTSC 00001005 | Handover-specific stalls unnecessary in the successful observed run |
| Restricted SPI integration of final two DXE drivers | flashrom VERIFIED; I subsequently booted DSM successfully | Persistent workaround successful on this unit |

I've listed only the combinations I actually tested; I did not perform a controlled factorial experiment proving each remaining delay necessary independently, nor am I making a statistical cold-boot reliability claim.

## EDK II changes and build

### 8. Source provenance

My recovery archive pins EDK II to commit `0f3867fa6ef0553e26c42f7d71ff6bdb98429742` (official `edk2-stable202411` tag). See [edk2-commit.txt](edk2-commit.txt) and [submodules.txt](submodules.txt).

My original archived diff included UHCI experiments, EHCI/USB bus fixes and a DSC debug print mask override. To keep the experiments separate from the final repair, the diff has been split *without changing the original hunks*:

- [0001-usb-recovery.patch](patches/0001-usb-recovery.patch): exact 38 added source lines in four files.
- [0002-original-build-config.patch](patches/0002-original-build-config.patch): exact one-line `PcdDebugPrintErrorLevel|0x80400043` override from the build environment.
- [experimental-uhci-diagnostics.patch](patches/experimental-uhci-diagnostics.patch): original optional UHCI logging changes, including noisy line-ending churn; NOT used for the final firmware.

The first two patches were checked and applied to exact upstream file blobs from the pinned commit. Each resulting Git blob hash matched the archive's corresponding destination hash prefix. This is source-level validation, not a recompiled binary or new hardware test. A local debug label (HLMO) is retained only inside the exact patch and is not a device serial, address or credential.

Clone a clean tree and verify the tag. Example dependency setup on Debian (package availability/version varies):

```bash
sudo apt install git build-essential uuid-dev nasm acpica-tools python3 python3-pip
git clone --branch edk2-stable202411 --recursive https://github.com/tianocore/edk2.git edk2
cd edk2
git checkout --detach 0f3867fa6ef0553e26c42f7d71ff6bdb98429742
git submodule update --init --recursive
git rev-parse HEAD > ../edk2-commit.txt
git submodule status --recursive > ../submodules.txt
make -C BaseTools -j"$(nproc)"
source edksetup.sh
```

Apply the two exact archived patches from an otherwise clean checkout. Set `GUIDE` to the absolute path of this extracted repository. The archive preserves CRLF source content, including its original mixed-line-ending DSC insertion; do not normalize it if attempting to reproduce the recorded original build.

```bash
GUIDE=/path/to/ds1512-recovery
git status --short  # Must be clean before applying.
git -c core.autocrlf=false apply --check --whitespace=nowarn "$GUIDE/patches/0001-usb-recovery.patch" "$GUIDE/patches/0002-original-build-config.patch"
git -c core.autocrlf=false apply --whitespace=nowarn "$GUIDE/patches/0001-usb-recovery.patch" "$GUIDE/patches/0002-original-build-config.patch"
git diff --stat
git diff --ignore-space-at-eol
```

Compare the exact submodule commit list before building. Do not apply the optional UHCI diagnostic patch for the final two driver builds.

### 9. Force a one-shot initial scan

I modified the following files:
- `MdeModulePkg/Bus/Usb/UsbBusDxe/UsbBus.h`: added `BOOLEAN ForceInitialScan;` to `USB_INTERFACE`.
- `UsbHub.c`: set `HubIf->ForceInitialScan = TRUE;` before the first `SignalEvent` for a root hub. The initial prototype only set it for full/low speed; the working version applies to all root hubs, including EHCI.
- `UsbEnumer.c`: copy and clear the flag at callback start; when forced, for each root port with no existing child, retrieve current status and enumerate if connected and not overcurrent, even if changes are zero. Clear change bits and continue. All later timer scans take the normal path.

Core logic (from the recorded initial diff; logging omitted here):

```c
ForceScan = RootHub->ForceInitialScan;
RootHub->ForceInitialScan = FALSE;
/* Within existing per-port loop, after handling old children: */
if (ForceScan && (UsbFindChild (RootHub, Index) == NULL)) {
  Status = RootHub->HubApi->GetPortStatus (RootHub, Index, &PortState);
  if (!EFI_ERROR (Status)) {
    if (USB_BIT_IS_SET (PortState.PortStatus, USB_PORT_STAT_CONNECTION) &&
        !USB_BIT_IS_SET (PortState.PortStatus, USB_PORT_STAT_OVERCURRENT)) {
      Status = UsbEnumerateNewDev (RootHub, Index, TRUE);
      RootHub->HubApi->ClearPortChange (RootHub, Index);
      continue;
    }
  }
}
UsbEnumeratePort (RootHub, Index);
```

`TRUE` is the existing `ResetIsNeeded` parameter, not a request to skip reset. The prototype can acknowledge port changes even if forced enumeration fails; a generalized upstream patch should review error handling, retry semantics, root port ownership and other controllers. This case-specific workaround has not undergone that review.

### 10. Reset timing workaround

In `MdeModulePkg/Bus/Pci/EhciDxe/Ehci.c`, I initially inserted register diagnostics immediately before and after the `EhcWriteOpReg` calls in:
1. `EhcSetRootHubPortFeature`, `case EfiUsbPortReset`
2. `EhcClearRootHubPortFeature`, `case EfiUsbPortReset`
3. `EhcSetRootHubPortFeature`, `case EfiUsbPortOwner`

The logs had PORTSC, USBCMD, USBSTS and the intended write value. They delayed execution implicitly through serial output. My later command history records how I replaced all six prints with `gBS->Stall (10000);` and then removed the two owner/handover stalls.

Final reset-only change, applied at both reset register writes (the existing state and bit masking are unchanged):

```c
gBS->Stall (10000);
EhcWriteOpReg (Ehc, Offset, State);
gBS->Stall (10000);
```

Four calls total, nominally 40 ms of additional time per complete root-port reset. They supplement the existing 50/20 ms waits in UsbBusDxe; they do not replace them. My archived source diff confirms all four placements exactly. Do not add a blanket delay before every register write.

Representative successful instrumentation on port 1 (hex):
```text
ASSERT BEFORE   PORTSC=00001005 CMD=00080031 STS=0000C008 WRITE=00001101
ASSERT AFTER    PORTSC=00001103 CMD=00080031 STS=0000C00C
DEASSERT BEFORE PORTSC=00001103 CMD=00080031 STS=0000C00C WRITE=00001001
DEASSERT AFTER  PORTSC=00001103 CMD=00080031 STS=0000C00C
... hub port 1 is reset
... device is of 2 speed
... device is now ADDRESSED at 1
... max packet size for EP 0 is 64
... device 1 is now in CONFIGED state
... Forced enumeration port 1 result=Success
```

The immediate read after deassertion still showed reset, so that single read alone is not failure: EHCI can complete reset asynchronously. The later port value was `00001005`, after successful enumeration. In the non-working case it instead ended at `00003000`. It is not safe to force port enable manually on EHCI; hardware enables high-speed traffic as a result of a successful reset.

### 11. Build both drivers

My recorded build configuration was X64/GCC5/MdeModulePkg. To reproduce it, run these commands from the working tree after applying only the final two fixes:

```bash
source edksetup.sh
build -a X64 -t GCC5 -b DEBUG -p MdeModulePkg/MdeModulePkg.dsc \
  -m MdeModulePkg/Bus/Pci/EhciDxe/EhciDxe.inf -n "$(nproc)"
build -a X64 -t GCC5 -b DEBUG -p MdeModulePkg/MdeModulePkg.dsc \
  -m MdeModulePkg/Bus/Usb/UsbBusDxe/UsbBusDxe.inf -n "$(nproc)"
```

Debug builds helped me observe enumeration; I used RELEASE builds for the firmware integration:

```bash
for module in Bus/Pci/EhciDxe/EhciDxe Bus/Usb/UsbBusDxe/UsbBusDxe; do
  build -a X64 -t GCC5 -b RELEASE -p MdeModulePkg/MdeModulePkg.dsc \
    -m "MdeModulePkg/${module}.inf" -n "$(nproc)" || exit 1
done
mkdir -p ../drivers
cp Build/MdeModule/RELEASE_GCC5/X64/EhciDxe.efi ../drivers/EhciDxePatchedRelease.efi
cp Build/MdeModule/RELEASE_GCC5/X64/UsbBusDxe.efi ../drivers/UsbBusDxePatchedRelease.efi
file ../drivers/*.efi
sha256sum ../drivers/*.efi
```

Verify the actual PE machine type of original and replacement modules using `file` and `objdump -f` (expected compatible x86-64 EFI driver in this successful case), and dependencies/UEFI protocol compatibility. My actual deployment binaries were 34,432 bytes EHCI and 37,888 bytes USB bus. Their hashes, useful only if exact archived binaries are provided:

```text
38bbe06bbce54d29d4346eaa6d5f940d20e395886b14b1dc89fc488a0b52ad25  EhciDxePatchedRelease.efi
daf223897c54cc96806f768178a6bd0f5ffc0c6e33832501d80f4553deb6bc47  UsbBusDxePatchedRelease.efi
```

A differently configured build may legitimately differ; size/hash similarity does not prove correctness. Never flash an untested build merely because it compiled. Keep the two EFI files and source/build manifest together.

## Reversible UEFI-shell testing

### 12. Load the replacement drivers without committing to SPI

Keep the external boot clone inserted before enumeration. It should contain a complete, verified clone of your own DOM, not an unknown download. Use SATA for the shell/build files. Identify actual EHCI controller and driver handles using `devices`, `drivers`, and `pci`.

Example from my machine (handles are examples):
```text
fs0:
drivers
devices
disconnect 7E 57
disconnect 8C 57
disconnect 8C 56
load -nc UsbBusDxeForcedAll.efi
load -nc EhciDxeReset10ms.efi
drivers
```

In my session A3 was the forced-all USB bus driver, A4 the reset-timing EHCI driver. `load -nc` loads without automatically connecting; **ConnectController can nevertheless cause other drivers to bind automatically to newly installed protocols**. The native USB bus driver 57 did automatically bind after EHCI was connected. Explicitly detach it to avoid accidentally testing stock code.

```text
connect 8C A4
drivers
disconnect 8C 57
connect 8C A3
stall 5000000
map -r
mm 40521068 -w 4 -MMIO -n
```

If `disconnect` says Not Found, check the binding rather than assuming success/failure. If duplicate EFI drivers were loaded, reboot or unload the unused verified handles; do not guess. Confirm the final bound driver counts.

Success criteria for this specific test:
- The flash drive was inserted before driver binding.
- The forced scan logs include connected, change=0000, then `Forced enumeration port 1 result=Success`.
- USB high speed (2), SET_ADDRESS success, EP0 maximum packet 64, device configured.
- Mass storage driver binds and both FAT partitions can be listed.
- `map -r` lists the USB path ending in `Pci(0x1D,0x7)/USB(0x1,0x0)`. Example fs1 and fs2. No physical replug needed.
- PORTSC eventually has connected and enabled bits set with owner clear (`00001005`).
- Verify reading files and boot the clone, including DSM access. Repeat after reboot, after completely removing mains power, and with the **actual release artifacts** before permanent integration. Do not rely on one unusually lucky boot or on debug logging itself.

Normal bootloader invocation on the verified first FAT partition:

```text
fs1:
ls
ls EFI\boot
\EFI\boot\SynoBootLoader.efi
```

The exact map prefix varies. I reached the shell, then booted DSM and accessed its web UI. My records do not include a complete boot console transcript or a statistically controlled cold-boot count. Before production disks are reintroduced, verify no unwanted firmware update/recovery utility is selected.

## Firmware extraction and reconstruction

### 13. Inspect the vendor-provided recovery image (do not flash it)

I found `DONE.fd` on the second DOM partition, a 2 MiB file with a valid-looking UEFI FV header at offset zero (signature `_FVH` at 0x28). I copied it as an immutable reference. It is not necessarily identical to the currently running firmware.

```bash
mkdir -p ~/nas-firmware
cd ~/nas-firmware
cp /mnt/dom2/DONE.fd DONE-original.fd
chmod a-w DONE-original.fd
file DONE-original.fd
sha256sum DONE-original.fd
xxd -l 128 DONE-original.fd
grep -abo '_FVH' DONE-original.fd
sudo apt install uefitool-cli
uefiextract DONE-original.fd
grep -inE 'Ehci|Uhci|UsbBus|UsbMass|DxeCore' DONE-original.fd.report.txt
```

Use a user-owned working directory. I initially encountered a permission error; fix the ownership of the specific work directory rather than making firmware or unrelated files globally writable.

Observed original modules:

| Module | FFS GUID | Original PE32 section size (incl. 4B section header) |
|---|---|---:|
| EhciDxe | CBD1EF97-59DB-4C8B-B60C-7274254F7FDF | 0x47e4 |
| UsbBusDxe | 240612B7-A063-11D4-9A3A-0090273FC14D | 0x4884 |
| UsbMassStorageDxe | 9FB4B4A7-42C0-4BCD-8540-9BCC6711F83E | 0x2ea4 |

I also found EhciPei and UsbBusPei in the extraction, but no native UhciDxe file. The two DXE drivers were inside a decompressed nested FV. A raw byte replacement in the compressed image is not valid. Retain the original FFS GUIDs, dependency sections, UI, version and remaining modules. Only PE32 bodies are targeted.

### 14. Build an appropriate replacement utility

On my Debian build host the package provided lowercase `uefiextract` and `uefifind`, but no UEFIReplace binary. Build the legacy utility separately:

```bash
sudo apt install build-essential git qtbase5-dev qt5-qmake
git clone --branch 0.28.0 --depth 1 https://github.com/LongSoft/UEFITool.git UEFITool-legacy
cd UEFITool-legacy/UEFIReplace
qmake uefireplace.pro
make -j"$(nproc)"
./UEFIReplace
```

Case matters: `UEFIReplace.pro` is not present; `uefireplace.pro` is correct. The compiled utility reports:
```text
UEFIReplace 0.28.0 - UEFI image file replacement utility
Usage: UEFIReplace image_file guid section_type contents_file [-o output] [-all] [-asis]
```

My clone resolved to commit `d9642c53e7b873fcce858ec2bea577f099b966d5`. I encountered Qt compiler deprecation warnings, but the utility built and ran.

### 15. Use the actual machine's BIOS region as the base

My initial trial replacing drivers in `DONE-original.fd` established that I could reconstruct the firmware, **but this was not the image I deployed**. When I subsequently read the BIOS region from the running SPI chip, it had a different hash, even though its target modules and major volume structure matched.

**Perform the two verified readouts in step 18 before this step.** Transfer the complete 4 MiB readout off the NAS; compare checksums across transfer. Extract the BIOS region using the verified flash descriptor boundaries:

```bash
# Example only for a verified identical observed layout.
dd if=spi-original-1.bin of=bios-current.fd bs=4096 skip=17 count=512
stat -c '%s' spi-original-1.bin bios-current.fd
sha256sum spi-original-1.bin bios-current.fd
chmod a-w spi-original-1.bin bios-current.fd
uefiextract bios-current.fd
```

Expected sizes: 4,194,304 and 2,097,152 bytes. Here 17 × 4096 = 0x11000 and 512 × 4096 = 0x200000. Do not assume those offsets on any other board; confirm flashrom's actual region report. Store actual hashes privately, not in this guide.

### 16. Replace the two PE32 sections

From the firmware working directory containing the extracted original BIOS and a verified copy of the exact tested EFI binaries:

```bash
REPLACE="$HOME/UEFITool-legacy/UEFIReplace/UEFIReplace"
DRIVERS=/path/to/verified/drivers
"$REPLACE" bios-current.fd \
  CBD1EF97-59DB-4C8B-B60C-7274254F7FDF 10 \
  "$DRIVERS/EhciDxePatchedRelease.efi" -o bios-current-ehci.fd
"$REPLACE" bios-current-ehci.fd \
  240612B7-A063-11D4-9A3A-0090273FC14D 10 \
  "$DRIVERS/UsbBusDxePatchedRelease.efi" -o bios-current-patched.fd
uefiextract bios-current-patched.fd
diff -u bios-current.fd.report.txt bios-current-patched.fd.report.txt
```

The utility takes section type `10` (hexadecimal PE32). Do not use `-all` unless a separately reviewed case justifies it. Confirm the target GUID appears exactly once in the intended DXE location.

In my reference-image trial, UEFIReplace warned about an unknown filesystem GUID `FFF12B8D-7696-4C8B-A985-2747075B4F50` and that nonempty padding contents would be destroyed after volume modifications. Those warnings should not be ignored blindly. The final-machine image must be checked for unrelated data loss; stop if structural differences cannot be explained. I cannot establish from my archive why the pad warning was emitted, or independently validate any destroyed padding content.

I recorded the following report differences for my actual BIOS base:
- Outer compressed volume image file grew from 0x84d12 to 0x87c51 bytes.
- Nested decompressed FV grew from 0x1b8000 to 0x1c0000 bytes.
- EHCI PE32 section grew from 0x47e4 to 0x8684; USB bus PE32 from 0x4884 to 0x9404.
- The nested FV still had 0x4290 free bytes; outer FV free space 0xf8360.
- UI, version and dependency sections retained the same sizes and CRCs.
- Subsequent PEI and other volume rows were unchanged. Entire region remained 0x200000 bytes.

Large compressed-area changes are expected when re-encoding a nested volume, even though only two uncompressed PE sections differ. However, the fact that the size remains correct is not enough to prove bootability.

### 17. Verify extracted PE32 bodies and unaffected regions

```bash
find bios-current-patched.fd.dump -type f \
  -path '*EhciDxe/1 PE32 image section/body.bin' -exec sha256sum {} \;
find bios-current-patched.fd.dump -type f \
  -path '*UsbBusDxe/1 PE32 image section/body.bin' -exec sha256sum {} \;
sha256sum "$DRIVERS/"*PatchedRelease.efi
```

I verified that both extracted body hashes matched their source EFI files exactly. Also compare original versus patched parsed reports beyond the two intended leaf sections; expect changes to ancestor headers, sizes, CRCs, compression and free space, not to unrelated leaf drivers. Confirm the raw bytes after the first 0x180000-byte BIOS FV are identical.

## SPI read, verification and restricted programming

### 18. Probe and capture at least two identical reads

Boot the temporary Alpine SATA environment without production drives. Use the rescue-only `iomem=relaxed` kernel argument and verify that it survived serial paste. On my board:

```bash
cat /proc/cmdline
apk add flashrom
flashrom -p internal
flashrom -p internal --wp-status
flashrom -p internal -V > /tmp/flashrom-probe.log 2>&1
grep -iE 'protect|PR[0-9]|lock|BIOS|erase|opcode|HSFS' /tmp/flashrom-probe.log
```

My initial probe failed with `Error accessing ICH RCRB ... /dev/mem mmap failed: Operation not permitted`. I resolved it by adding the correctly spelled `iomem=relaxed`. Do not force operations if chipset identification fails.

Actual probe (abridged):

```text
Found chipset "Intel ICH10R".
Warning: Setting BIOS Control at 0xdc from 0x0a to 0x09 failed.
New value is 0x0b.
The Flash Descriptor Override Strap-Pin is set.
FREG0: Flash Descriptor region (0x00000000-0x00000fff) is read-write.
FREG1: BIOS region (0x00011000-0x00210fff) is read-write.
FREG3: Gigabit Ethernet region (0x00001000-0x00010fff) is read-write.
Found Micron/Numonyx/ST flash chip "N25Q032..3E" (4096 kB, SPI).
Protection range: start=0x00000000 length=0x00000000 (none)
Protection mode: disabled
```

Verbose output also reported BIOS interface lockdown and BIOS lock enable set, BIOS write enable set, HSFS 0x4008 (FLOCKDN=0), FRAP 0x0000ffff and BP0–BP2 unset. No explicit PRx values were printed in the captured excerpt. A read-write descriptor report and disabled chip WP do not guarantee that all writes will succeed. Do not remove protections or force a write based solely on these lines. The chip's WP operation was marked untested by flashrom; OTP memory, if present, was not captured by the normal dump.

Read twice before any write:

```bash
flashrom -p internal -r /tmp/spi-original-1.bin
flashrom -p internal -r /tmp/spi-original-2.bin
sha256sum /tmp/spi-original-1.bin /tmp/spi-original-2.bin
cmp /tmp/spi-original-1.bin /tmp/spi-original-2.bin
```

I obtained two 4 MiB dumps with identical SHA-256 hashes, and `cmp` returned success. Transfer them to a separate workstation and verify again. Do not use `--flash-contents` to substitute an assumed dump. Retain an immutable original off-device. If reads disagree, investigate; don't reconstruct from uncertain input.

I used netcat for transfers on an isolated LAN (`nc -l 9000 > spi-preflash.bin` on workstation, `nc BUILD_HOST 9000 < /tmp/spi-preflash.bin` on NAS). Prefer SSH/SCP when available; these contain private machine data. Netcat is unauthenticated/unencrypted. Check size and hash after every transfer.

### 19. Fresh snapshot and offline reconstruction

I took a fresh full SPI read just before flashing. It had a different hash from my initial read, but its first 0x180000-byte BIOS FV matched the original. That is why I built the final image by **splicing the patched DXE volume into the fresh full dump** rather than restoring an earlier full SPI image.

```bash
flashrom -p internal -r /tmp/spi-preflash.bin
sha256sum /tmp/spi-preflash.bin
```

Transfer and compare the hash privately. The observed region layout:

| SPI offsets (inclusive) | Usage |
|---|---|
| 0x00000000–0x00000fff | Intel flash descriptor |
| 0x00001000–0x00010fff | Gigabit Ethernet region |
| 0x00011000–0x00210fff | BIOS region |
| 0x00011000–0x00190fff | First, 0x180000-byte BIOS FV containing compressed DXE volume |
| 0x00191000–0x00210fff | Remaining BIOS bytes, including other FVs/configuration; preserved |
| 0x00211000–0x003fffff | Remaining flash address range; preserve without making unsupported claims about its content |

My original Python check asserted the full dump length and matching hash, confirmed that bytes outside the first BIOS FV in the patched region were unchanged, compared that entire FV against the fresh dump, and assembled:

```python
candidate = fresh[:0x11000] + patched_bios[:0x180000] + fresh[0x191000:]
```

The included **offline-only** helper [scripts/reconstruct_spi.py](scripts/reconstruct_spi.py) implements an equivalent process, adds a descriptor/GbE prefix check, refuses to overwrite inputs, verifies the erase-aligned range and emits a layout. It assumes the verified historical layout, not automatic hardware discovery. It does not evaluate cryptographic firmware signatures, SPI protections, or hardware bootability. All seven included synthetic-data tests passed during preparation of this guide; they exercise the exact splice and layout, rejection of stale/out-of-range inputs, size checks, no-op detection and overwrite protection. Run them with `python3 -m unittest discover -s tests -v`. They do not operate on a real SPI dump or device.

On the workstation after independent PE/FV validation:

```bash
python3 scripts/reconstruct_spi.py \
  --original spi-original-1.bin \
  --fresh spi-preflash.bin \
  --patched-bios bios-current-patched.fd \
  --output spi-patched-final.bin \
  --layout spi-layout.txt
sha256sum spi-patched-final.bin
cat spi-layout.txt
```

SPI changes I observed:
```text
First changed byte: 0x00011058
Last changed byte:  0x00098c98
Changed bytes: 553928
```

4 KiB aligned layout I used for the actual flash:
```text
00011000:00098fff dxe
```

The boundaries are inclusive. This is the precise historical range, within the BIOS region and 4 KiB aligned. The entire unused remainder of the first BIOS FV, NVRAM/other FVs, descriptor, Ethernet data and remaining SPI bytes outside the range were preserved in the candidate. A new reconstruction may produce a different range; review it, do not hardcode the historical end address. Transfer the resulting full-size image and layout into the temporary rescue system, and compare SHA-256 and layout content to the workstation. Do not paste a historical hash from someone else's machine.

### 20. Final pre-write gates

I used a fresh backup and verified candidate for my repair, but I did not have a physical programmer. For a repeatable, responsible recovery, stop unless all of the following hold:

- [ ] Physical SPI recovery option and verified off-device backups available.
- [ ] Correct board/chip/region sizes confirmed.
- [ ] Production disks physically disconnected.
- [ ] Stable power and uninterrupted serial/OS access.
- [ ] Actual candidate release drivers have passed RAM-loaded enumeration and boot tests.
- [ ] Original and rebuilt FV structures and driver dependencies reviewed; extracted EFI binaries match.
- [ ] Fresh full SPI read matches the candidate outside the intended erase-aligned write range.
- [ ] The actual region is writable without forced flags; unexpected protection warnings investigated.
- [ ] Recorded SHA-256 and locally received candidate/layout match.
- [ ] No vendor image or other machine's SPI dump used as the write base.

For the repeated fresh read immediately before write, if changes are found even outside the range, rebuild the candidate using the newest dump to avoid stale content; if any changes intersect the target DXE FV, stop and investigate.

### 21. Restricted write and readback

**Do not run the next command unless the pre-write gates have passed. This command can brick a board.** The following is the command I ran successfully, from a directory holding the verified full image and layout:

```bash
flashrom -p internal -l spi-layout.txt -i dxe -w spi-patched-final.bin -V
```

Use the layout and include region to bound the write. Do not use `-f`, `--noverify`, `--noverify-all`, or erase the entire flash. Keep the system powered until the tool exits. If verification or a write fails, **do not reboot** while a recovery-capable Linux session survives; preserve the log and current readback, and evaluate restoration of the verified original region or external recovery. Do not repeatedly erase or blindly retry.

My successful flash output:
```text
Reading old flash chip contents... done.
Updating flash chip contents...
Erase/write done from 11000 to 98fff
Verifying flash...
VERIFIED.
Runtime from programmer init to shutdown: 0min33sec
```

My full transcript showed individual 4 KiB and 64 KiB erase operations within the selected range, followed by programming and readback. My programming session took 33 seconds; that is not a promised time.

Recommended additional post-write readback (my original capture ends with flashrom's own full verification; I did not record an independent readback):
```bash
flashrom -p internal -r spi-postflash.bin
sha256sum spi-postflash.bin spi-patched-final.bin
cmp spi-postflash.bin spi-patched-final.bin
```

If runtime-controlled data differs, inspect and compare the restricted range and all other regions before assuming success. Independently validate the SPI image and do not reboot on unexplained differences.

## Post-flash acceptance and restoration

### 22. Verify autonomous boot

After successful write/readback and a clean reboot, with the recovery drive or known-good clone attached, verify:

```text
drivers
devices
map -r
```

A properly patched firmware must enumerate the already-inserted USB storage without having to reload `EhciDxe` and `UsbBusDxe` manually, and the path/files should match the cloned DOM. Then test DSM kernel/initramfs launch and web UI. After the SPI write, I booted DSM successfully and confirmed that the web UI worked. My archive contains the terminal VERIFIED line and screenshots of the subsequent recovery.

Recommended acceptance:
- Cold boot with USB already connected; repeat several times.
- Confirm hotplug, reconnect and USB mass-storage reads.
- Check normal boot with temporary SATA rescue disk removed.
- Check consistent PCI paths, port state, and kernel logs.
- Confirm no regression of serial access, network links, storage enumeration or other USB ports.
- Keep a spare boot clone and verified firmware backup independent of the NAS.

### 23. Restore the original storage pool

Power off cleanly and unplug before reinstalling drives. Reinsert the original drives in their recorded bays; detached/parked drives are not a license to initialize them. Access DSM via the existing normal workflow. On any migration/recovery prompt, read the operation summary carefully. Do not approve an initialization or volume creation that destroys existing data. Verify each disk identity privately, storage pool/volume status, SMART status, mounted filesystem read-only checks when appropriate, shared folders, packages and services. Back up irreplaceable files promptly.

After reintroducing my disks, I had DSM running again and could access my pool. I did not retain a full exported post-repair RAID/SMART report here, so I am not claiming sector-by-sector data validation or comprehensive long-term storage integrity. Do not use this case to infer that other arrays are healthy.

## Root cause and remaining uncertainties

### 24. Postmortem of DSM's last update

I examined my saved DSM logs and found the following sequence:

| Event | Date/time as logged |
|---|---|
| Critical small update from 25556-7 to 25556-8 completed, reboot requested | 20 Nov 2026 |
| Repeated `synoboot` sector-zero and buffer I/O errors; device reappeared with a different SCSI address | 25 Nov 2026, 12:36 local |
| Automatic update 25556-8 → 25556-9 starts | 13 Dec 2026, 03:13:55–56 local |
| Update application finished | 13 Dec 2026, 03:14:00 local |
| Orderly system reboot initiated | 13 Dec 2026, 03:14:31 local |
| DSM 6.2 build 25556-9 finished boot after repair | 23 Dec 2026, 20:41:01 local |

Relevant sanitized lines:
```text
2026-11-25T12:36:01+01:00 [HOST] kernel: end_request: I/O error, dev synoboot, sector 0
2026-11-25T12:36:01+01:00 [HOST] kernel: Buffer I/O error on device synoboot, logical block 0
2026/12/13 03:13:56 start critical update to buildnumber: 25556 original smallfixnumber: 8 new_smallfixnumber: 9
2026/12/13 03:14:00 Finished apply small update!
2026-12-13T03:14:31+01:00 [HOST] synopoweroff: System is going to reboot
2026-12-23T20:41:01+01:00 [HOST] root: == DSM 6.2 25556-9 finished boot up ==
```

Investigative commands on DSM (copy logs securely; redact usernames, hostname, MAC, IP and drive serials before disclosure):

```bash
cat /var/log/synoupdate.log
cat /var/log/upstart/dsmupdate.log
cat /var/log/upstart/auto-smallupdate.log
tail -n 100 /var/log/synopoweroff.log
grep '^2026-12-13T03:' /var/log/messages
grep -iE 'synoboot|I/O error|bios|firmware|FvUpdate|DONE\.fd|25556' /var/log/messages
grep -iE 'bios|firmware|boot|kernel|grub' /var/log/dpkg_upgrade.log /var/log/dpkg.log
```

My package-manager grep returned no matching lines. `zgrep` was not installed on DSM, so I did not exhaustively examine compressed rotated logs. Preserve actual timezone information; some earlier logs were timestamped in 2001 or a different timezone. The displayed clock skew is not a measurement of USB physical-layer timing.

### 25. Evidence and confidence

| Hypothesis / finding | Confidence | Evidence |
|---|---|---|
| A firmware USB enumeration/reset issue prevents normal boot on this unit | Confirmed as a contributing failure | Missing initial mappings, hotplug success, failed reset/handover, repeat success after two driver changes, successful persistent repair |
| One-shot enumeration is needed for some already-connected ports | Supported by controlled rebind/hotplug observation | Connected/enabled port with zero change bits is skipped by normal path; forced scan reaches the device |
| Reset timing is sensitive | Strong experimental support | Serial logging changed behavior, deliberate six-stall and four-stall variants succeeded; no proof which individual delay is necessary |
| Original DOM/USB path was intermittently unreliable before the update | Confirmed at system log level | Repeated synoboot I/O errors in November; full-speed negotiation reported; successful later imaging does not negate intermittent errors |
| The DSM update caused the original failure by rewriting BIOS | Unproven | Update and orderly reboot logged, prior I/O errors predate it; no verified pre-update firmware image or BIOS-flash log |
| The reboot exposed an existing marginal USB/boot problem | Plausible | Temporal association plus earlier I/O errors and timing-sensitive pre-OS enumeration |
| Physical DOM controller or NAND degradation | Plausible, not isolated | Existing transport errors and unreliable negotiation; no USB protocol analyzer, controlled independent DOM tests or NAND diagnostics |
| Chipset PHY, board power, connector or oscillator aging | Hypothesis only | Timing sensitivity is compatible with several mechanisms; no scope/clock/power measurements or component substitution |
| RTC/CMOS clock skew explains USB timing failure | Not established | Alpine logs explicitly said clock skew and adjusted OpenRC mtime, DSM recorded 2001 dates; these concern wall-clock/file times, not proof of USB clock drift |
| RAM-related nonboot conditions share the same root cause | Unproven | No memory-controller, DIMM or electrical timing measurements linked them to USB |
| All DS1512+ and all Synology BLOD cases fixed | Unsupported | Single successful unit; BLOD is a symptom with multiple possible causes |

My main conclusion: **I demonstrated timing-sensitive EHCI root-port reset behavior and change-event-dependent USB enumeration on my NAS.** I fixed those observed firmware-level symptoms, while the aging original DOM remains a separate reliability concern. An aging oscillator, power supply, device controller, BIOS timer or serial-output latency can be investigated independently; none should be promoted to a proven physical cause without measurements.

## Recovery archive and DOM replacement

### 26. Archive locally and off-site

Keep private backups in at least two independent locations. My recovery kit was about 139 MiB and contained:

```text
recovery-private/
  firmware/
    spi-original-1.bin
    spi-preflash.bin
    spi-patched-final.bin
    bios-current.fd
    bios-current-patched.fd
    spi-layout.txt
  dom/
    synology-dom.img
    synology-dom.map
  drivers/
    EhciDxePatchedRelease.efi
    UsbBusDxePatchedRelease.efi
  source/
    edk2.patch
    edk2-commit.txt
    submodules.txt
  README.txt
```

Generate your own manifest:
```bash
cd recovery-private
find firmware dom drivers source -type f -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
sha256sum -c SHA256SUMS
```

I initially had permission problems with my recovery kit. After correcting ownership, I verified that the original and deployed SPI hashes matched their recorded values. I planned to back it up to Google Drive, although I did not document confirmation of that upload. Keep an off-NAS backup. Do not publish these images, unique manifests, MAC/serial data, disk bay maps or unredacted photos. Review every source artifact before publication; the repository .gitignore is a precaution, not a complete security boundary. Do not disable updates indefinitely without considering security; for unsupported DSM, isolate network exposure and review updates before applying, retaining an independent recovery route.

### 27. Permanent DOM replacement (future work)

After repairing my NAS, I ordered a Micron 2 GB industrial SLC eUSB module. I have not yet documented its installation or long-term operation. My external Kingston clone remains the known-working substitute.

The e230 family offers 2.0 mm low-profile variants in 5 V (MTEDCBE) and 3.3 V (MTEDCBR); standard-height variants use 2.54 mm. A matching connector shape does not establish voltage, orientation, or data pair compatibility. Verify the specific DS1512+ header, connector height, key, pinout, actual supply voltage, and mounting clearance before insertion. An incorrect voltage can damage the module. Related models have community reports of replacing the DOM; they are not proof that all variants are interchangeable. Some stock-firmware or DSM configurations may require a particular USB VID/PID for `synoboot` handling. I have already booted a clone from external USB with the patched firmware on my unit, but behavior for the new internal module still needs testing. Preserve the original image, test a clone on the new module before deploying and verify the destination device path before writing. Do not disclose the original `vender` data.

## References and evidence limits

### Primary case evidence

- My serial-shell captures, EDK II source diffs, Linux rescue output and SPI flashrom transcript from the 23 Dec 2026 repair.
- My archived EDK II diff, exact commit and submodule manifest; source patches are linked above.
- My saved DSM log excerpts: `synoupdate.log`, `/var/log/messages`, `/var/log/synopoweroff.log` and Upstart logs. I've reproduced only sanitized selected lines.
- My screenshots and recovery notes confirm the working web UI and return of the pool; I do not have a complete serial boot log or formal post-repair health export in these records.

### Technical references

- [EDK II stable202411 release / pinned source](https://github.com/tianocore/edk2/tree/0f3867fa6ef0553e26c42f7d71ff6bdb98429742)
- [EDK II EHCI driver](https://github.com/tianocore/edk2/blob/0f3867fa6ef0553e26c42f7d71ff6bdb98429742/MdeModulePkg/Bus/Pci/EhciDxe/Ehci.c)
- [EDK II USB bus enumeration](https://github.com/tianocore/edk2/blob/0f3867fa6ef0553e26c42f7d71ff6bdb98429742/MdeModulePkg/Bus/Usb/UsbBusDxe/UsbEnumer.c)
- [Intel EHCI specification](https://www.intel.com/content/dam/www/public/us/en/documents/technical-specifications/ehci-specification-for-usb.pdf) (PORTSC reset and ownership semantics)
- [UEFITool 0.28.0](https://github.com/LongSoft/UEFITool/tree/0.28.0)
- [flashrom project](https://flashrom.org/) / [flashrom manual](https://man.archlinux.org/man/flashrom/flashrom.8) (region layouts and verification)
- [GNU ddrescue manual](https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html)
- [Micron e230 datasheet](https://www.mouser.com/datasheet/2/671/eusb_MTED_230_embedded-1283723.pdf)
- [Related community DS412+/DS1512+ DOM repair thread](https://www.synoforum.com/threads/ds412-not-booting-serial-console-shows-efi-internal-shell-missing-boot-devices-but-efi-partition-on-internal-storage-seems-intact.3916/page-7) (anecdotal, not proof of this case's mechanism)

### Outstanding before an upstream submission or wider recommendation

- Rebuild from the exact patch/submodule manifest in a controlled environment and compare binary hashes or explain build differences; I did not retain all exact GCC/NASM versions or generated build configuration.
- Test each patch independently and compare reset-only variants with different delays and repeated cold starts. Verify behavior on unrelated hardware.
- If possible, capture port transitions with hardware instrumentation and test the original DOM independently of the NAS; do not assert age-related PHY/oscillator drift without evidence.
- Capture a full clean boot and sanitized final storage-health report, preferably along with an independent post-write SPI dump.
- Obtain and verify an external hardware recovery method before recommending persistent flashing to others.
- Resolve licensing for the original documentation and helper scripts, and keep checking future contributions for private data. Do not attach OEM firmware or device images.

I'm sharing my **case-specific recovery workflow** with source-level validation, not a supported Synology service procedure or a guarantee of success. I've published only source patches, documentation and an offline helper, with machine-specific binaries and dumps deliberately excluded.

## Licensing

EDK II patch context and upstream source retain their existing copyright notices and BSD-2-Clause-Patent license; see [LICENSES/EDK2.txt](LICENSES/EDK2.txt) and the pinned upstream tree. No additional license is assigned here to the original case-study documentation or standalone helper scripts pending the maintainer's license choice.
