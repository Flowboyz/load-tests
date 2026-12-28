# Physical-Device Verification Test Packs (`PHYSICAL_DEVICE_TEST_PACKS.md`)

> Browser emulation must **never** be represented as physical-device certification.  
> Every pack below remains **`PENDING HUMAN DEVICE TEST`** in the QA Dashboard until attributable human evidence (tester, device, OS/browser, carrier, build SHA, verdict, recording/screenshot link) is submitted via **`http://157.245.37.48:2004`** (`POST /api/human-evidence`).

---

## Covered RTC Scenarios (16 Human-Only + Cross-Platform Checks)
`RTC-006`, `RTC-011`, `RTC-012`, `RTC-020`, `RTC-021`, `RTC-022`, `RTC-068`, `RTC-069`, `RTC-070`, `RTC-071`, `RTC-072`, `RTC-073`, `RTC-075`, `RTC-076`, `RTC-077`, `RTC-078`, `RTC-099`

## Packs
1. **Android Chrome (Mobile Web)** — Front/rear camera switching, Bluetooth audio routing, Wi-Fi ↔ mobile data handover (both directions, 5 cycles), Nigerian carriers (MTN/Airtel/Glo/9mobile), portrait/landscape rotation, large system font wrapping.
2. **iOS Safari (Mobile Web)** — No tempStream preflight regression, H.264 moving remote video, front/rear camera switching, Bluetooth/speaker routing, Wi-Fi ↔ mobile data handover, Dynamic Type scaling & Dismiss accessibility.
3. **Native Android (`konn3ct-mobile`)** — Foreground service background/resume, screen lock/unlock, incoming phone call interruption, battery-saving mode, Bluetooth & earpiece/speaker routing, carrier handovers.
4. **Native iOS (`konn3ct-mobile`)** — `AVAudioSession` background/resume (`#2737`), lock/unlock, cellular call interruption, non-mirrored rear camera (`#2717`), Low Power Mode, carrier handovers.
5. **iPadOS (Safari & Native)** — 5+ participant video tile aspect ratios (`#2738`), Split View & rotation (`#2694`), large-font join scrollability (`#2719`), lock/unlock & background/resume.
6. **Desktop Browsers (Chrome, Edge, Firefox, macOS Safari)** — Real speaker/microphone acoustics, USB/Bluetooth hot-plug, tab backgrounding & autoplay prompt recovery, keyboard & screen-reader Dismiss accessibility.
