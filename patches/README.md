# Source patches

The files here are extracted unchanged from my original repair archive
`edk2.patch`. Base: EDK II commit
`0f3867fa6ef0553e26c42f7d71ff6bdb98429742` (edk2-stable202411).

| Patch | Purpose | Final build |
|---|---|---|
| 0001-usb-recovery.patch | Four reset-only 10 ms stalls; one-shot initial scan on all root hubs | Yes |
| 0002-original-build-config.patch | Original DSC debug-mask override | Yes, for historical build configuration |
| experimental-uhci-diagnostics.patch | Earlier frame-list DMA and readback debug instrumentation; large CRLF churn | No |

The first two patches together contain 39 additions in five files. Before and after hashes were verified by applying the patches to the exact upstream file blobs:

| File | Before (Git blob) | After (Git blob) |
|---|---|---|
| Ehci.c | b4f1a5079914bb2056484fe1dc58953f7a75203b | 828bb9feacf98fbdbe2bd5a92255d34d5422dacc |
| UsbBus.h | 21a24218fce8bb2154c3ae061d9a7c0301fd1d18 | 614d1e302b2f717a5f465f616dc4d5f7df9e31c4 |
| UsbEnumer.c | b3a40639f28052b4d076ec72dfef84967d906e14 | d958c1086ef4a7bc53e2d242c82354a9878b1d1b |
| UsbHub.c | 1a473d099892d2dd3723b7556615f8e263383813 | 4849368ad30eb6d48955c8da8a4324b84868d4e2 |
| MdeModulePkg.dsc | ebceafcdd0ffd711c9db10d73a5531181965a980 | 3ecf63fd4a762bb874b0d27e5d2f3178533983b6 |

These are Git object hashes of open-source files, not hardware identifiers.
Original patch hunk bytes and line endings were preserved. The archived local
debug label is retained for fidelity. No fresh full EDK II build or hardware test
was performed in preparing the guide. Follow the main README for build and RAM
testing. The optional UHCI patch is provided as historical evidence only, not a
recommended modification.

EDK II upstream source is licensed under BSD-2-Clause-Patent as indicated by its
source file headers. See [the upstream license](../LICENSES/EDK2.txt). Keep notices and attribution if redistributing the patches or upstream files. Original documentation and standalone helper scripts have no additional license assigned pending my license choice.
