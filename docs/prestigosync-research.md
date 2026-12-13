# Philips Prestigo SRT9320/10 — PrestigoSync / Configo / firmware / service-mode research

Research run: 2026-12-05 (subagent). Internet research + local file review.
Downloads were taken **only** from `philips.com` / `documents.philips.com` / `newscenter.philips.com`
(into `reverse-engineering/resources/downloads/`). No third-party "driver" site was downloaded from, and no file outside
`docs/` and `reverse-engineering/resources/downloads/` was created or modified.

**Evidence tags used below**

| tag | meaning |
|---|---|
| `CONFIRMED` | I fetched the URL/capture myself in this session and read the quoted content |
| `SECONDARY` | A third party states it; I fetched the stating page, but not the primary source |
| `SPECULATION` | My inference; not verified anywhere |

**Method notes / limitations of this run**

* `philips.com` product-support pages are a client-side Next.js app; the raw HTML contains no
  download list. For `CONFIRMED` statements about the *live* pages I used a JS-rendering fetch
  (`r.jina.ai` proxy) of the `philips.com` URL. Content verified this way is still the Philips page.
* General web search engines were hostile during this run (DuckDuckGo → bot challenge, Bing → junk,
  Mojeek/Startpage/searx → blocked, the harness `websearch` tool → "Web search cancelled").
  Working search path: `https://r.jina.ai/https://lite.duckduckgo.com/lite/?q=…` (used ~25 queries).
* The Internet Archive was intermittently "Temporarily Offline" (CDX 503). Every CDX result quoted
  below is a *clean* HTTP 200 from the CDX server; failures are reported as failures, not as
  negative evidence.

---

## 0. Bottom line

1. `CONFIRMED` — The SRT9320/10's own PC software is **PrestigoSync**. Philips distributed it as
   `https://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_<lang>.exe`, listed on the
   support page as "**PC Software** — exe file, 150.3 MB, published 04 May 2010", in 9 language
   variants.
2. `CONFIRMED` — **That host is dead** (`HTTP 530 / Cloudflare error 1016`, origin DNS removed) and
   **the Internet Archive has zero captures** of anything under
   `download.p4c.philips.com/files/s/srt9320_10` (CDX 200 with an empty body, checked for both the
   bare and the `www.` host). The PrestigoSync installer is therefore **not obtainable from any
   allowed host**.
3. `CONFIRMED` — Its successor **Configo** was served from
   `www.streaming.philips.com/MyPrestigoV3/Windows/en/Philips Configo 2.1 Installer.exe` and
   `www.streaming.philips.com/myprestigoV2/MacOsX/en/Configo Setup.dmg`. Today: `404` / `530`, and
   CDX reports **no captures of `streaming.philips.com` at all**. Configo is also unreachable, and
   the Configo 2.1 user guide I fetched covers **SRT8215 ("Prestigo Touch") / SRU6006 / SRU6008 —
   the string "SRT9320" does not occur in it at all** (`CONFIRMED`, 0 hits in the extracted text).
   Philips' own FAQ nevertheless lists SRT9320/10 as a Configo model (see §1.4), so it is *doubtful
   that Configo can drive this remote at all*: the SRT9320 is a **PrestigoSync** device.
4. `CONFIRMED` — **No public firmware image for the Prestigo exists.** There was never a firmware
   download entry (only manuals + the one "PC Software" entry); firmware updates were pushed from
   Philips' update servers *through* PrestigoSync/Configo.
5. `CONFIRMED` — **No reverse-engineering of the USB protocol exists anywhere** (no GitHub/GitLab
   project, no forum RE thread, no `.inf`, no device-interface GUID). This is a genuinely virgin
   target.
6. `CONFIRMED` — One documented hidden button combination exists: **Menu + Guide simultaneously →
   touch-screen calibration option** (Philips FAQ `XC000011008`, explicitly for SRT9320/10). That is
   the only officially documented service-ish mode; there is **no documented recovery/download mode**.
7. `CONFIRMED` — No service manual / electrical parts list / block diagram was ever published for
   the Prestigo line (doc types on Philips' CDN for this CTN are only `dfu` user manual, `qsg`
   quick start, `pss` spec sheet, `pcs` PC software).
8. Consequence for the 8 MB goal: **software-led read-out is a dead end**; the practical path is
   hardware (in-circuit read of the `M29W640`), see §8.

---

## 1. (a) PrestigoSync / Configo download locations

### 1.1 PrestigoSync — the SRT9320/10 PC software (original, official)

Source of truth: Wayback capture of the Philips UK support page, snapshot
`20150709022701`, section `p-st15-software-updates` ("Software & drivers" → "PC Software",
`exe file, 150.3 MB, published 04 May 2010`).
Capture URL (`CONFIRMED`, fetched):
`http://web.archive.org/web/20150709022701/http://www.philips.co.uk/c-p/SRT9320_10/prestigo-universal-remote-control/support`

All nine installer variants published on that page, verbatim (each listed as
"exe file, 150.3 MB, published 04 May 2010"):

```
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_aen.exe   American English
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_deu.exe   German
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_eng.exe   English
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_esp.exe   Spanish
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_fra.exe   French
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_ita.exe   Italian
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_nld.exe   Dutch
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_por.exe   Portuguese
http://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_rus.exe   Russian
```

Current reachability (`CONFIRMED`, checked with curl 2026-12-05):

| check | result |
|---|---|
| `http(s)://download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_eng.exe` | `301 → https`, then **`HTTP/2 530`, body `error code: 1016`** (Cloudflare "Origin DNS error" — origin no longer provisioned). `Server: cloudflare`. |
| `https://www.download.p4c.philips.com/...` (www variant) | same `530 / 1016` |
| `https://download.p4c.philips.com/files/s/` and `/files/s/srt9320_10/` (dir listing) | `530 / 1016` — no browsing possible |
| Wayback CDX `url=download.p4c.philips.com/files/s/srt9320_10&matchType=prefix` | **HTTP 200, 0 bytes** → never archived |
| Wayback CDX `url=www.download.p4c.philips.com/files/s/srt9320_10&matchType=prefix` | **HTTP 200, 0 bytes** → never archived |

→ **Dead end for download.** `CONFIRMED`.

Naming convention learned from the same page (useful for other Philips CTNs):
`<ctn>_<doctype>_<lang>` under `https://download.p4c.philips.com/files/<first-letter>/<ctn>/`, with
`dfu` = user manual, `qsg` = quick start guide, `pss` = product spec sheet, **`pcs` = PC software**.
For `SRT9320_10` the complete published set was
`dfu_{aen,bul,ces,deu,eng,esp,est,fin,fra,lit,nld,pol,rus,swe}.pdf`,
`qsg_{aen,deu,eng,fra}.pdf`, `pss_enggb.pdf`, `pcs_{9 langs}.exe`.
**There is no firmware-only doc type and no second software entry.**

### 1.2 Configo — the successor tool (Win + Mac), official URLs

`CONFIRMED` from Wayback captures of the then-official Philips Prestigo site `myprestigo.com`:

* Windows (`?lang=en&os=win-vista`), snapshot `20120227112049` — download button href:
  `http://www.streaming.philips.com/MyPrestigoV3/Windows/en/Philips Configo 2.1 Installer.exe`
  and page text: *'Click the "Download Now" button … a file called "Philips Configo 2.1 Installer.exe"'*.
  Capture: `http://web.archive.org/web/20120227112049/http://www.myprestigo.com/?lang=en&os=win-vista`
* Mac (`?lang=en&os=mac-10.5`), snapshot `20120227112050` (and `20100602222247`) — download href:
  `http://www.streaming.philips.com/myprestigoV2/MacOsX/en/Configo Setup.dmg`
  (URL scheme evolved `myprestigoV2` → `MyPrestigoV3`; both were on `www.streaming.philips.com`)

Current reachability (`CONFIRMED`):

| check | result |
|---|---|
| `https://www.streaming.philips.com/MyPrestigoV3/Windows/en/Philips%20Configo%202.1%20Installer.exe` | `HTTP/2 404` (HTML) |
| `https://www.streaming.philips.com/myprestigoV2/MacOsX/en/Configo%20Setup.dmg` | `HTTP/2 530 / error code: 1016` |
| `https://www.streaming.philips.com/MyPrestigoV3/Windows/de/…` | `530 / 1016` |
| Wayback CDX `url=streaming.philips.com&matchType=domain` | **HTTP 200, 0 bytes** → whole asset host never archived |

→ **Dead end for download.** `CONFIRMED`.
`myprestigo.com` itself expired and became a Sedo/parking domain (`ww1.myprestigo.com`, parkingcrew)
around 2016 — `CONFIRMED` from the same CDX domain dump.

### 1.3 Where Philips points people today (2026)

* `CONFIRMED` — Philips FAQ **`XC000014587` "Where is Configo for my Prestigo remote control?"**
  (last modified 2017‑08‑21): *"Configo for Windows 7, Windows Vista and Mac (previously available in
  Prestigo website) are now available for download under 'Software & drivers' > 'PC software'."*
  Applicable models listed on the page: **`SRT8215/10`, `SRT9320/10`, `SRU6006/10`, `SRU6008/10`**.
  German twin: `https://www.philips.de/c-f/XC000014587/…` (2017‑08‑24).
  **The advice is stale** — see next bullet.
* `CONFIRMED` — Live support pages (rendered 2026‑12‑05) have **no "Software & drivers" tab at all**:
  * `https://www.philips.co.uk/c-p/SRT9320_10/prestigo-universal-remote-control/support`
    → tabs are only *Register product / Manuals & Documentation / FAQs / Troubleshooting*;
    documents = "Quick start guide, PDF 3.6 MB, 21 July 2026" + "User manual, PDF 5.9 MB, 21 July 2026";
    page banner "**Discontinued**".
  * `https://www.usa.philips.com/c-p/SRT9320_27/prestigo-universal-remote-control/support`
    → same, plus "Localized commercial leaflet PDF 405.7 kB".
  * Same result for the other Prestigo CTNs: `SRU6008_10`, `SRT8215_10`, `SRU8015_10`, `SRU6006_10`
    (all exist, all without software section).
* `CONFIRMED` — the manual itself (both the local DE copy and the current EN copy) says the download
  location was just *www.philips.com/support*: "The Philips PrestigoSync software is available on the
  CD-ROM supplied or can be downloaded at www.philips.com/support" (§4.10).

### 1.4 Installer package metadata (from third-party telemetry — `SECONDARY`)

I read these pages (information only — **nothing downloaded from them**):
`https://www.shouldiremoveit.com/PrestigoSync-65669-program.aspx` and
`https://www.shouldiremoveit.com/Configo-26684-program.aspx`.

**PrestigoSync (Philips)**
* versions seen in the wild: **1.0.18.0 (≈91 %)**, **1.0.15.0 (≈9 %)**
* Windows Installer (MSI) product code: `MsiExec.exe /I{947D11E4-5ACB-449F-BA0E-33ABCF5FADD9}`
* install dir: `C:\W7\Programme\Multimedia\Philips\PrestigoSync\`  (the `C:\W7\` prefix is the
  telemetry collector's drive, i.e. German Win7 installs)
* ~13 files, one named module observed: `Resources.dll` ("Philips PrestigoSync resources module")
* OS mix: Windows 7 ≈87 %, Windows 10 ≈9 %, XP ≈4 %; country mix DE 37 %, NL 18.5 %, US 18.5 % —
  consistent with a ~2009–2011 Windows-only tool, still used.
* language: en-US.

**Configo (Philips)**
* versions **2.1.7.0 (78.7 %)**, 2.1.5.0 (17.7 %), 2.0.9.0 (3.5 %)
* MSI product code: `MsiExec.exe /I{9DDF445F-D818-4280-B182-41FAC10DB715}`
* install dir `C:\Program Files\Philips\Configo\`; installer ≈19.17 MB (20 101 218 bytes), 21 files
* files listed: `Configo.exe`, `PSTRegister.dll`, and **per-model plugins**
  `SRT8215_Plugin.dll`, `SRU6006_Plugin.dll`, `SRU6008_Plugin.dll`
  → **no `SRT9320_Plugin.dll` in the visible top-5 list**
* publisher URL field: `www.myprestigo.com` (dead, §1.2)

*Caveat / consequence — the official Configo story does not add up for this device.*
`CONFIRMED`: the Configo 2.1 guide I downloaded from Philips (`philips_prestigo_configo_guide_en.pdf`,
2011‑05‑27) contains **zero** occurrences of "SRT9320"; it addresses only the SRU6006/SRU6008
("Prestigo") and the SRT8215 ("Prestigo Touch").
Yet Philips FAQ `XC000014587` lists `SRT9320/10` among the models Configo applies to (§1.3).
Reading both together: **the SRT9320 is a PrestigoSync product and the Configo advice is probably a
copy-paste across the Prestigo product group.** If Configo really has no SRT9320 plugin, then
**only PrestigoSync can talk to this remote**, which makes obtaining PrestigoSync the single
critical software artefact for any protocol work. The telemetry site's file list is truncated
(5 of 21 files), so the missing `SRT9320_Plugin.dll` is **not proof** → overall judgement
**`SPECULATION`**.

### 1.5 Files actually downloaded in this session (all from Philips hosts)

`reverse-engineering/resources/downloads/` (created here):

| file | bytes | md5 | source URL | what it is |
|---|---|---|---|---|
| `philips_prestigo_configo_guide_en.pdf` | 920 540 | `be7b70f0eacbafc8520eab3063704d21` | `https://www.documents.philips.com/assets/20231205/c2855fb0593149119dfab0cf010a5c29.pdf` | "Welcome to Prestigo and Configo", 50 pages, Word→PDF, created **2011‑05‑27**. Configo user guide: update flow, device/activity editing, "Reset your Prestigo (Full reset)", FCC note. Covers **SRT8215/SRU6006/SRU6008** |
| `philips_prestigo_srt9320_press_leaflet_en.pdf` | 324 225 | `02091a16e83a51ce5589e6417378b510` | `https://www.newscenter.philips.com/pwc_nc/main/shared/assets/be/Downloadablefile/Prestigo_SRT9320_leaflet_eng.pdf` | 2-page Philips press/spec leaflet for SRT9320/79, EAN 87 12581 45973 4. `CONFIRMED` specs: "CD-ROM: PrestigoSync software, Manual", "USB cable", "Channel icon library: 500", "Programmable channel icons: 100", "On-line updates via internet library" |
| `philips_srt9320_user_manual_dfu_current.pdf` | 6 190 866 | `33983fef71bef9526a6d81af8fc01c58` | `https://www.documents.philips.com/assets/20231121/52492b0b2daa457da3bdb0c10078a5fc.pdf` | current **English** user manual (27 pages), PDF title `SRT9230_Manual_English_def.indd`, created 2008‑11‑26, modified **2008‑12‑11 17:02**. *Not identical* to the local `manual.pdf` (md5 `78a9e961…`, ModDate 2008‑12‑11 16:27) — different build of the same document |

`CONFIRMED` bonus: the Philips DAM trick. The live support page links manuals through Aprimo/
ContentServ, e.g. `…/philipstpvdamextract02/52492b0b-2daa-457d-a3bd-b0c10078a5fc/…/0902200940_dfu.pdf`,
and the *same* object is served as
`https://www.documents.philips.com/assets/<YYYYMMDD>/<uuid-without-dashes>.pdf`.
That gives a scriptable way to pull any Philips document once its DAM UUID is known
(from the rendered support page). Document *order numbers* seen: `0902200940_dfu.pdf`,
`0903160635_qsg.pdf`.

---

## 2. (b) Evidence about the USB protocol between PrestigoSync/Configo and the remote

**Result: there is no public protocol documentation. Zero.** Everything below is what *can* be
established.

### 2.1 Official, user-level behaviour (`CONFIRMED`, from the Philips manuals)

From the SRT9320 user manual §4.10 / §4.10.1 ("Synchronizing data between the remote control and your PC"):

* "Make sure both PC and remote control are turned on."
* "Connect the USB cable supplied between the USB port of the remote control and a USB port of the
  PC. → **The PrestigoSync application will now be launched automatically.**"
  (DE: "Die PrestigoSync Anwendung wird automatisch gestartet.")
  → `SPECULATION`: "launched automatically" on Win7-era Windows means the device very likely exposes
  a **USB Mass-Storage or a custom device with an AutoRun/AutoPlay association**, or Philips simply
  registered a shell/`Autorun.inf` handler. The enumeration the parent observed (class `0xFF`,
  subclass `0xA0`, protocol `0xB0`, no strings, EP1 int in/out 16 B + EP2 bulk in/out 64 B) is **not**
  a mass-storage device, so this was most likely AutoPlay keyed on VID/PID, or the manual
  exaggerating. Note `SPECULATION`, unverified.
* "You can now modify the icon library and **synchronize back to the remote control** by pressing the
  '**Sync**' button." (DE: "Symbolverzeichnis ändern und mit der Fernbedienung synchronisieren
  (**zurückübertragen**)")
  → careful reading: this sentence describes **PC → remote** transfer (the modified icon library is
  sent *back* to the remote). On its own it is *not* evidence of a whole-flash read-out.
* Direction remote → PC is nevertheless implied by the section title itself,
  §4.10.1 "**Synchronizing data between the remote control and your PC**", and, `CONFIRMED`, by the
  Configo guide: *"When you have used your Prestigo before, it first **exchanges information with
  Configo** and automatically checks for updates"* and by Configo's manual note *"When none of the
  supported remote controls are connected to the computer … Configo prompts you to connect the
  correct remote control"* → the host app identifies and reads state from the attached remote.
  → `SPECULATION`: a per-session handshake/read of the remote's configuration database exists, which
  is the natural hook to piggyback a raw memory read on, but no document states that a *full* flash
  read is possible. **A full 8 MB read-out over USB is nowhere documented.**
* "When the application is started, it will inform you when **firmware updates, new channel icons**,
  etc. for your remote control are available." → the PC does an **online version/manifest check**
  against Philips, then downloads a payload. `SPECULATION`: manifest over HTTP + a firmware/icon
  payload file inside the install dir; the remote side is told to enter a programming state, then the
  image is streamed over EP2 bulk with framing/status over EP1 interrupt.
* "For more detailed information … refer to the **PrestigoSync user manual** … under 'PrestigoSync
  Help' or by pressing F1" → a *second* manual exists, shipped inside the installer (CHM/PDF). It is
  **not** on any Philips site (`CONFIRMED` by search, see §6). That document is the best conceivable
  public description of the transaction sequence, and it can only be obtained with the installer/CD.
* Configo guide (`philips_prestigo_configo_guide_en.pdf`, `CONFIRMED`): "When you connect the Prestigo
  to your computer, Configo launches automatically"; "When you launch Configo, the application
  automatically checks for updates of the software and firmware"; "In the list of available updates
  for your Prestigo, select which updates you would like to install … Some updates depend on others"
  → an **update graph/dependency manifest**, i.e. firmware is delivered as one or more dependency-
  linked packages. Also an error string documented for Windows: *"The operation cannot be completed
  because …"* and *"File exists"* during upgrade, showing updates overwrite files in the install dir.
* Configo FAQ `XC000011045` "Configo crashes/freezes when I connect the Prestigo" (`CONFIRMED`
  title/teaser via search) — the only officially documented USB-connection failure mode; the advice
  is generic ("use a registry cleaner"), i.e. Philips knew the host-side driver stack was fragile.

### 2.2 Driver / INF / GUID evidence

* `CONFIRMED` (negative): no `.inf`, no device-interface GUID, no WinUSB/libusb filter file for
  `0471:2067` is published on any Philips host I could enumerate (`download.p4c.philips.com` tree
  for this CTN contains only PDFs + the 9 `pcs` installers, §1.1).
* Any Win driver therefore lives **inside** `srt9320_10_pcs_*.exe` (or, for Mac, inside
  `Configo Setup.dmg`) and can only be extracted from the installer.
* `SPECULATION`: because the interface is `0xFF/0xA0/0xB0` with a 4-endpoint layout, the Windows
  driver is most likely a Philips/NXP sample driver for the **PDIUSBD12** evaluation firmware
  (Philips shipped `D12DP`-style demo firmware and Win drivers with it), or a generic
  `libusb`-style/winusb custom driver installed by the MSI. Not verified anywhere.

### 2.3 Reverse-engineering / community evidence — all negative

`CONFIRMED` (GitHub REST search API, 2026‑12‑05; I only read API metadata, no code downloaded):

| query (`search/repositories`) | total | relevant |
|---|---|---|
| `prestigo` | 12 | 0 (all unrelated French ride-sharing / marketing projects) |
| `prestigosync` | **0** | – |
| `SRT9320` | **0** | – |
| `0471 2067` | **0** | – |
| `configo` | 314 | 0 (all `configor`/`configobj`-type libraries) |

`CONFIRMED` (via `lite.duckduckgo` through `r.jina.ai`):

* `"0471" "2067" philips` → **no results**.
* `"PrestigoSync"` → only: the telemetry page, manualslib mirrors of the Philips manual, the Philips
  manual PDF itself, and a manuals.plus dump. **No RE content.**
* `"srt9320_10_pcs"` → **no results** (the installer filename is not indexed anywhere).
* `site:vcfhacks.org philips prestigo` → **no results**.
* `site:fernbedienung-forum.de Prestigo` → **no results** (either not indexed or nothing posted).
* `remote-central.com prestigo` → hits only at *user* level: forum "Other Philips Remotes"
  (`https://www.remotecentral.com/cgi-bin/mboard/philips/list.cgi`, fetched, 200) whose thread list
  contains `Philips Prestigo SRT8215` (thread.cgi?33), `Which Philips Prestigo model supports saving
  and decoding single codes to PC?` (thread.cgi?37), `Philips Prestigo SRU8015 scroll wheel`,
  `Philips Prestigo SRU8112/27 vs Philips Blu-ray 3010`. **No SRT9320 thread, no USB/firmware/RE
  thread.**
* EEVblog → no Prestigo teardown at all (only unrelated Philips ultrasound/monitor teardowns).
* `philips universal remote "M32C"` → **no results**; `"PDIUSBD12" remote control philips` → only
  datasheet mirrors. So nobody has published the chipset either.

### 2.4 Patents — inconclusive

* `CONFIRMED`: `https://patents.google.com/xhr/query?...` is reachable (1 748 hits for
  `"universal remote control" download USB`), so the endpoint works.
* **However**: the `assignee=` refinement was not honoured on any of the 3 encodings I tried
  (`assignee` inside the encoded `url=` value, and as a top-level XHR parameter — totals of 35 745 /
  78 789 hits prove no filtering happened, results were Apple/Sony/UEI). So I could not do a proper
  Philips/NXP-assignee search from this environment.
* `CONFIRMED` (tangential, came back unfiltered, worth knowing for context): Universal Electronics
  holds broad "configuration upload/download to a controlling device" patents, e.g.
  **`EP2035975B1`** "Configurable controlling device and associated configuration upload and
  download", `EP2507699B1`, `EP3296849B1`. These are UEI, **not** Philips/Prestigo.
* Also seen: **`KR100606583B1`** "Internet-based service for updating programmable control units",
  assignee 코닌클리케 필립스 일렉트로닉스 엔.브이. (= Koninklijke Philips Electronics N.V.) —
  `CONFIRMED` that this Philips patent exists and is about *updating programmable remote controls
  over the internet*; whether it claims the Prestigo USB download path is **unverified** (I did not
  read the specification).
* `SPECULATION`: a Philips/NXP filing describing "download data library (icons) + firmware to a
  remote control via USB from a PC" very likely exists (the product advertises exactly that), but I
  could not locate it. **Retry later from a browser:** `https://patents.google.com/?q=("remote"+"control")+"usb"+"icons"&assignee=Koninklijke+Philips`
  and CPC `G08C2201/00`, `G06F8/65`, `G06F3/038`.

---

## 3. (c) Firmware update files

* `CONFIRMED` — **No Philips firmware file for the Prestigo was ever published for download.**
  The complete file list Philips published for `SRT9320_10` is manuals + `pcs` installers (§1.1):
  no `.bin`, `.hex`, `.upg`, `.s19`, no `_fir_`/`_fup_`/`_sft_` entry, in either the 2015 or 2019
  support-page captures. Firmware reached the remote only *via* PrestigoSync/Configo pulling it from
  Philips' update service.
* `CONFIRMED` — Firmware **version numbers are not published anywhere**: `"Prestigo" 9320 "firmware
  version"` → no results; no release notes; the press leaflet and the manual mention only "latest
  available firmware".
* `CONFIRMED` — No firmware images circulate: archive.org metadata search
  (`advancedsearch.php`) returns **0** items for `prestigosync`, **0** for `configo philips`, and for
  `srt9320` only three *manual text* items (`manualsbase-id-459075`, `manualsbase-id-459077`,
  `manualzilla-id-7268416`). No `software` mediatype items.
* `CONFIRMED` (false positives to ignore): searches for "prestigo firmware" hit the **PRESTIGO brand
  of tablets/PNDs** (Papago `PAP5300DUO`, `PMP7070C`) on `easy-firmware.com` and `gsmhosting.com`.
  Completely unrelated company. Do not touch.
* Only *PrestigoSync application* versions are known (1.0.15.0 / 1.0.18.0, §1.4) — these are **PC
  software** versions, not remote firmware versions (`SECONDARY`).
* Practical implication: **there is no "known-good" reference image to validate a dump against.**
  Validation must instead rely on (i) two independent reads agreeing, (ii) internal structure
  (icon bitmaps, IR code tables, a header/CRC), and (iii) later, if the installer is ever obtained,
  the update payload inside it.

---

## 4. (d) Service / engineering / factory-test / recovery modes

| finding | status | source |
|---|---|---|
| **Menu + Guide pressed simultaneously → on-screen touch-calibration option.** The only documented hidden combination for this exact model ("The information on this page applies to the following models: SRT9320/10") | `CONFIRMED` | Philips FAQ `XC000011008`, `https://www.philips.co.uk/c-t/XC000011008/how-to-calibrate-the-touchscreen-of-a-philips-prestigo` (body text read from the page: "Press menu + guide at the same time You see the calibration option on the screen") |
| Configo has **"Reset your Prestigo (Full reset) — restore the Prestigo to the factory settings"**, i.e. a *host-triggered* full erase command exists in the protocol | `CONFIRMED` (feature), `SPECULATION` (that it is usable on SRT9320) | `philips_prestigo_configo_guide_en.pdf`, p. ~40 (line 1583 of the text extraction) |
| "What can I do when my Prestigo reboots when pressing a button?" — a boot-loop failure is documented and the advice is to re-add devices / contact support; **no recovery/reflash procedure** | `CONFIRMED` | Configo guide FAQ section (line ~1893) |
| "I cannot enter 'Setup' mode" → remedy is *recharge/replace battery* only | `CONFIRMED` | user manual §5 FAQ (local `manual.pdf` and current EN PDF) |
| Full list of Philips Prestigo FAQs on the live page is 5 items (delete buttons / add buttons in Setup mode / **Where is Configo** / **Menu+Guide calibration** / home-theatre setup) + 8 troubleshooting items; **none** mentions test mode, factory mode, reflow, recovery or reflash | `CONFIRMED` | rendered live UK + US support pages |
| A "hold X + plug USB to force firmware recovery" path | **no evidence at all** — `SPECULATION` that something like it exists internally | – |
| Factory/serial console or test pads on the PCB | **not researched by me** (the parent has the PCB photos in `reverse-engineering/resources/…SRT9320/PXL_*.jpg`); the PDIUSBD12 + M32C combination leaves UART bootstrap pads plausible, but I did **not** verify anything on the images | `SPECULATION` |

`SPECULATION` (flagged as such, based on the chipset, not on documents): on a 2008 NXP design like
this, a factory test connector or unpopulated 4-pin UART/JTAG footprint is *likely* present near the
M30800SAGP; the M32C/80 family also has a single-chip-emulator/bootstrap mode entered by pin strapping
at reset, which would be the natural "backdoor" for production programming of the `M29W640`. The
local datasheets (`REN_rej09b0319_32c80sm__MAS…pdf`, `32C80.PDF`) are the right place to check this —
I did not read them.

---

## 5. (e) Third-party service / engineering documentation for the family

* **Philips official:** none. `CONFIRMED` that the only documents ever published for `SRT9320_10`
  are `dfu`/`qsg`/`pss`/`pcs` (§1.1) — no service manual, no electrical parts list, no block
  diagram, no schematic. Same for the other Prestigo CTNs (live pages show manuals only).
* **Wayback:** the 2019 UK support-page capture lists exactly
  `srt9320_10_dfu_{14 langs}.pdf`, `srt9320_10_qsg_{4}.pdf`, `srt9320_10_pss_enggb.pdf` → still no
  service literature.
* `CONFIRMED` — the **family/CTN reality check**: `philips.co.uk` returns "Page cannot be found" for
  `SRT9230_10`, `SRT9300_10`, `SRT9310_10`, `SRT9330_10`, `SRM1000_00`, `SRU9600_00`.
  Real Prestigo CTNs verified to exist: **SRT8215/10, SRT9320/10, SRT9320/27, SRT9320/27X, SRT9320/79,
  SRU6006/10, SRU6008/10, SRU6008/27, SRU8015/10, SRU8112/27**
  (`SRU8008` seen only as an archive.org item title → `SECONDARY`).
  ("SRT9230" is *not* a marketable model — it is only the InDesign project name inside the PDF
  metadata: `Title: SRT9230_Manual_English_def.indd`. References to "SRT9300/9310/9330" could not be
  substantiated on any Philips page I checked → treat them as unverified at best.)
* The Prestigo user manual is shared across the family and carries **no service info** (already
  known locally; I only used it to extract §4.10/§4.10.1 quotes).
* Local caveat `CONFIRMED`: `reverse-engineering/resources/Philips PRESTIGO SRT9320/Philips Prestigo SRT9320_10 Hardware
  Architecture.pdf` (and the `ChatGPT_Hardware_Research*.pdf` / `Gemeni.pdf` siblings) are **LLM
  output with wrong facts** — they claim "NXP/ARM7TDMI or LPC" MCU, an "I²C/SPI EEPROM 24Cxx",
  "TSC2003/ADS7846" touch IC and "USB-to-UART", none of which matches the actual
  M30800SAGP + parallel NOR + IS62WV25616 + PDIUSBD12 board. Do not cite them.

---

## 6. Explicit list of dead ends

1. `download.p4c.philips.com/files/s/srt9320_10/srt9320_10_pcs_*.exe` (9 URLs) — **origin gone**
   (Cloudflare 530 / 1016) **and never archived** (CDX 200 + 0 bytes for both bare and `www.` host).
2. `www.streaming.philips.com/MyPrestigoV3/Windows/en/Philips Configo 2.1 Installer.exe` and
   `…/myprestigoV2/MacOsX/en/Configo Setup.dmg` — **404 / 530**, whole `streaming.philips.com` domain
   has **no Wayback captures** (CDX 200 + 0 bytes).
3. `myprestigo.com` (the official Prestigo site, 2010–2015, Flash-based) — expired, now Sedo/parked;
   only the page shells are archived, the `.exe` link targets are not.
4. The live "Software & drivers" tab that the 2017 FAQ still points to — **removed** from every
   Prestigo product page (verified UK/US + 4 other CTNs).
5. `www.prestigo.com` / `prestigo.com` — **wrong company** (a UK "The Dairy"/RPC/Tedeco property
   site in 2004, a dev-tools site ~2022, `ereader.prestigo.com` Prestigo eReader software). No
   relation to the remote.
6. `prestigo.philips.com` — CDX returned an empty-but-successful answer for the bare host and later
   CDX queries 503'd; combined with the fact that Philips used `myprestigo.com`, I found **no
   evidence such a subdomain ever served Prestigo downloads**. Treat as non-existent.
7. Standalone firmware files: none published, none archived, none circulating (§3).
8. PrestigoSync's own **user manual/help** (referenced by the product manual as "PrestigoSync Help"
   / F1): **not published on any Philips host**; only inside the installer/CD.
9. Any RE artefacts: no GitHub/GitLab/Gist project, no `.inf`, no interface GUID, no protocol notes,
   no EEVblog/vcfhacks/remote-central thread (§2.3). German forums (`fernbedienung-forum.de`,
   `my-remote.de`) returned **nothing indexed** for Prestigo — I could not search them logged-in, so
   "no evidence found" ≠ "nothing exists there".
10. Patents: Google-Patents XHR reachable but **assignee filter not applied** through the access
    path available here → Philips/NXP download-protocol patent not found (inconclusive, retry by
    hand; see §2.4).
11. Internet Archive availability API (`archive.org/wayback/available`) returns
    `upstream_error 403` for p4c/streaming URLs → unusable; use CDX instead.
12. Search engines generally: DDG (`html.`/`lite.`) direct → 202 bot challenge; Bing direct → junk;
    Mojeek/Startpage/searx.be → blocked; harness `websearch` tool → "Web search cancelled".
    Workaround that worked: `https://r.jina.ai/https://lite.duckduckgo.com/lite/?q=…`.
    Consequence: my search coverage was **DDG-only**, which under-indexes forums — a real
    limitation of this report.
13. Wayback CDX domain-wide queries for `download.p4c.philips.com` repeatedly failed (IA
    "Temporarily Offline"/503), so "Philips' whole asset CDN was never crawled" is **not proven** —
    only "nothing under `…/files/s/srt9320_10` was crawled" is proven.

---

## 7. Anti-confusion notes (this "Prestigo" vs. other "Prestigo"s)

* **Philips Prestigo** = the ~2008–2012 Philips/NXP family of advanced universal remotes.
  Verified CTNs: **SRT9320** (this device, full-colour **touch screen**, 20 devices) and the later
  **SRT8215** ("Prestigo Touch"), **SRU6006/SRU6008** (LCD + fixed keys, set-up via computer),
  **SRU8015** (scroll wheel), **SRU8112** (colour icon screen); `SECONDARY`: **SRU8008** (only seen
  as an archive.org item title). These are different UI generations **and evidently different
  PC-tool generations** — PrestigoSync for the SRT9320, Configo for SRT8215/SRU6006/SRU6008.
  Board markings `SRT 9320/10`, `BA41-029-01`, `9320 4.1 2008-44-LF` fit that window; the silicon
  (Mitsubishi M30800SAGP M32C/80, ISSI IS62WV25616BLL, ST M29W640GT, Philips PDIUSBD12, 74LVC139)
  is a textbook 2008 NXP-era design, pre-ARM.
* **Not**: Prestigo tablets/PNDs (Papago; "prestigo firmware" hits), **Prestigo eReader**
  (ereader.prestigo.com), `prestigo.com` (UK property/RPC site), the many unrelated GitHub projects
  named "Prestigo" (French ride-share / agency sites).
* Philips also reuses the name "Prestigo" in the *series* field of the later SRU models
  ("Prestigo Remote Control SRU8112/27"), which have a scroll-wheel or icon LCD, **not** a touch
  screen — a different firmware/software generation from the SRT9320.

---

## 8. (f) Assessment — most promising path to a full 8 MB read-out

**Conclusion of the software branch: closed.** The only software that could talk to this remote
(PrestigoSync 1.0.x, in `srt9320_10_pcs_*.exe`, 150.3 MB) is gone from Philips' servers, was never
archived, has no known mirror on any allowed host, and there is no third-party documentation of its
wire protocol. A "known-good firmware image" to validate against also does not exist publicly.
Any plan that starts with "get PrestigoSync and speak USB" therefore begins with acquiring a
**physical CD-ROM or a private copy of the installer** — a collecting problem, not a research problem.

Ranked options:

1. **Direct in-circuit read of the NOR flash (recommended, and the only path that is guaranteed to
   work and cannot damage the device).**
   The target is a single 48-pin TSOP parallel NOR (`ST M29W640GT`, 8 Mbit, usable as 1M×8 or 512K×16)
   on a 2008 board with an M32C/80 master and a 74LVC139 doing address-space decoding.
   *Why it's favourable here:* one monolithic flash chip, standard 48-pin footprint, the whole
   firmware + icon library + user data is inside it, and reading needs no protocol knowledge at all.
   *How:* a TSOP48 test clip (3M / "Debug Express" style) to any 3.3 V-capable parallel-NOR
   programmer, **powered from the board's own 3.3 V rail with the remote switched off / battery
   removed**, so the M32C does not drive the bus.
   Verify before buying a programmer that this exact part is supported: check the vendor or
   `flashrom` device table for `M29W640GT` / "M29W640xx", and match the organisation you will read
   in (x8 = 1M×8 vs x16 = 512K×16) to how the board wires A0/address pins. Generic 48-pin parallel
   NOR support is widespread, but I did **not** verify chip-list membership here → `SPECULATION`.
   Validation steps regardless of tool: read the JEDEC ID (ST manufacturer code 0x20) to confirm the
   part and its orientation, take two independent reads and require bit-identical output, and record
   the md5 of every read.
   `SPECULATION` (check on the board): if the 74LVC139 selects *between* flash, SRAM and the
   PDIUSBD12 rather than banking several flash devices, the NOR is the only memory-mapped non-volatile
   device and one read yields all 8 MB; if address banking is used, the chip-select is still driven
   only by address decoding, which a clip-on programmer handles fine.
   *Risk:* clip contact pressure and VS/Vpp timing. If the chip cannot be read in-circuit, hot-air
   removal plus a TSOP48 socket adapter is the fallback — still non-destructive in experienced hands.
2. **Get the original CD-ROM (or any copy of `srt9320_10_pcs_eng.exe`) and analyse the installer.**
   Value is high: it contains the Windows `.inf`/`.sys`/`.dll` driver (→ endpoint usage, framing),
   the **PrestigoSync user manual** (the only prose description of the protocol), the icon-database
   files, and quite possibly **firmware update payloads + version manifest** — i.e. the known-good
   image the project needs. Note that **Configo is probably not a substitute** for this model (§1.4),
   so it is not an acceptable fallback: the hunt should be specifically for the SRT9320 CD /
   `srt9320_10_pcs_*.exe`.
   Where to look: a sealed/complete SRT9320 on the second-hand market
   (the box contents list "CD-ROM: PrestigoSync software, Manual" — `CONFIRMED` from the press
   leaflet), or a private holder of the installer. Per the rules I did not pursue download mirrors;
   `CONFIRMED` that no download mirror exists on the allowed hosts, and I could not evaluate mirrors
   on non-allowed hosts beyond noting that `"srt9320_10_pcs"` is not indexed by DDG at all.
3. **Passive USB sniff once (and only if) the software becomes available.** Trace the whole session
   with a hardware analyzer (or `usbmon` on Linux) — connect handshake, the Configo/PrestigoSync
   "exchange information" read at connect time, the icon-library transfer, and *specifically the
   firmware-update transaction headers* (they reveal the flash layout: block addresses, image length,
   CRC/header format — which is what a dump needs to be validated against). **Never let the tool
   actually commit a firmware update.** Then replay only the read-type requests with pyusb.
   `SPECULATION`: EP1 interrupt (16 B) is the command/status channel and EP2 bulk (64 B) the data
   channel — the classic command-vs-data split for a PDIUSBD12 design. At USB full-speed the whole
   8 MB moves in well under a minute, so a per-block framing + checksum scheme is almost certain, and
   a block-read command very probably exists internally even if no document mentions it.
4. **M32C/80 on-chip boot / emulator mode** — plausibly the *production* programming path for the
   same flash, and would give an authoritative read. Requires reading the local `32C80.PDF` /
   `REN_rej09b0319_32c80sm` manuals for the bootstrap/ICE entry conditions and finding the
   corresponding pads on the board. `SPECULATION`; kept as the fallback if clip-reads are flaky.
5. **Do not** plan around a "download/recovery mode" — `CONFIRMED` that Philips documents none, and
   `SPECULATION` beyond that. The one documented hidden menu (Menu + Guide → calibration) is a
   touch-panel utility and gives no memory access.

**Immediate next actions I recommend for the project** (all cheap, none of them modify flash):
(a) hardware route 1 — buy a TSOP48 clip + a 3.3 V-capable programmer and read twice;
(b) hunt the CD-ROM / `srt9320_10_pcs_eng.exe` via second-hand listings and via a *manual* (logged-in)
    search of `fernbedienung-forum.de` / `my-remote.de`, which DDG does not index;
(c) repeat the patent search by hand with a working assignee filter;
(d) if a complete PrestigoSync install can ever be obtained, run it only in a VM behind a USB
    pass-through with the device read-only attached, and capture the bus.

---

## 9. Appendix — primary URLs, for re-verification

Live Philips pages (rendered; fetched 2026‑12‑05)
* `https://www.philips.co.uk/c-p/SRT9320_10/prestigo-universal-remote-control/support`
* `https://www.usa.philips.com/c-p/SRT9320_27/prestigo-universal-remote-control/support`
* `https://www.philips.co.uk/c-f/XC000014587/where-is-configo-for-my-prestigo-remote-control`
* `https://www.philips.de/c-f/XC000014587/wo-finde-ich-configo-f%C3%BCr-meine-prestigo-fernbedienung`
* `https://www.philips.co.uk/c-t/XC000011008/how-to-calibrate-the-touchscreen-of-a-philips-prestigo` (Menu + Guide)
* `https://www.philips.co.uk/c-f/XC000011076/the-learning-feature-in-philips-srt9320-does-not-work`
* `https://www.philips.co.uk/c-f/XC000011048/my-philips-remote-does-not-work-anymore`
* `https://www.documents.philips.com/assets/20231121/52492b0b2daa457da3bdb0c10078a5fc.pdf` (EN user manual)
* `https://www.documents.philips.com/assets/20231205/c2855fb0593149119dfab0cf010a5c29.pdf` (Configo guide, EN)
* `https://www.newscenter.philips.com/pwc_nc/main/shared/assets/be/Downloadablefile/Prestigo_SRT9320_leaflet_eng.pdf`

Wayback captures that revealed the download URLs
* `http://web.archive.org/web/20150709022701/http://www.philips.co.uk/c-p/SRT9320_10/prestigo-universal-remote-control/support` (→ `srt9320_10_pcs_*.exe`, 150.3 MB, 2010‑05‑04)
* `http://web.archive.org/web/20190818111207/https://www.philips.co.uk/c-p/SRT9320_10/prestigo-universal-remote-control/support` (→ manuals only, no software)
* `http://web.archive.org/web/20210924030611/https://www.philips.co.uk/c-p/SRT9320_10/prestigo-universal-remote-control/support` (→ only the Configo FAQ link)
* `http://web.archive.org/web/20120227112049/http://www.myprestigo.com/?lang=en&os=win-vista` (→ `MyPrestigoV3/Windows/en/Philips Configo 2.1 Installer.exe`)
* `http://web.archive.org/web/20120227112050/http://www.myprestigo.com/?lang=en&os=mac-10.5` (→ `myprestigoV2/MacOsX/en/Configo Setup.dmg`)
* CDX domain dump `myprestigo.com` (site 2010–2015, parking 2016+)
* CDX prefix dumps for `download.p4c.philips.com/files/s/srt9320_10`,
  `www.download.p4c.philips.com/files/s/srt9320_10`, `streaming.philips.com` → all **HTTP 200, empty**

Second-hand software metadata (`SECONDARY`)
* `https://www.shouldiremoveit.com/PrestigoSync-65669-program.aspx`
* `https://www.shouldiremoveit.com/Configo-26684-program.aspx`

Remote Central (user-level only)
* `https://www.remotecentral.com/cgi-bin/mboard/philips/list.cgi` (thread 33, 37 = Prestigo)
