# Non-Working Amiga Productions

Inventory of Amiga Demozoo productions in `data/amiga/*.toml` that currently do not run cleanly under the automated Amiberry gate/player, plus unexported NAS archives that failed to unpack.

All newly triaged diagnoses were produced by Codex investigations and independently verified by validator sub-agents against the NAS files, `tools/amiga/scene.db`, and full multi-seed Amiberry runs.

## Summary

| Category | Count |
|---|---:|
| `result = "unknown"` | 70 |
| `result = "broken"` | 70 |
| `result = "crashes-later"` | 26 |
| `result = "unsupported"` | 25 |
| **Total non-working in `data/amiga/*.toml`** | **191** |
| Unexported NAS `unpack-error` (remaining) | 20 |
| Unexported NAS `no-bootable-media` | 309 |
| Unexported NAS `no-files-on-nas` | 1018 |

## Unknown (`result = "unknown"`) (70)

Productions that did not pass the automated gate and are not yet proven permanently broken or unsupported (e.g. silent short intros below the gate activity threshold, missing unidentified fonts/libraries, Amiberry black-screen rendering issues, or pack/launcher limitations).

| ID | Title | Group | File | Why it doesn't work |
|---:|---|---|---|---|
| `362` | The Red Roses | Rats | `data/amiga/t.toml` | The visible text screen survives replay, but the gate has insufficient activity to certify it. |
| `2165` | Mutually Excluded | Crusaders | `data/amiga/m.toml` | The generated floppy reaches an AmigaDOS command error. A reliable boot for the loose executable remains unverified. |
| `7622` | Galerie | Stellar | `data/amiga/g.toml` | The archive startup sequence runs Galerie with CPU mode and mixing-rate arguments. The player needs a way to start that sequence with the archive root as its working directory. |
| `18081` | Tahiti | Interpol | `data/amiga/t.toml` | The archived launcher uses filenames that differ from the ZIP contents. Correcting the paths and passing the original options in a temporary startup starts the demo. |
| `18868` | Tahiti 3 | Interpol | `data/amiga/t.toml` | The archived launcher uses filenames that differ from the ZIP contents. A corrected temporary startup plays the video and sound on an A1200/060. |
| `19444` | Project N | Nuance | `data/amiga/p.toml` | The executable returns to AmigaDOS without showing the intro on the tested A1200 setups. The launch failure remains undiagnosed. |
| `20271` | Enemy of Referee | Ephidrena / Grey Park | `data/amiga/e.toml` | Enemy of Referee runs when the executable receives a soundtrack number. The current entry syntax needs a bundled launcher or an argument field to reproduce that launch. |
| `20360` | Megademo IV 2 | Artwork | `data/amiga/m.toml` | The native AGA build reaches the title on the 68060 and stalls there. Mouse and joystick input do not advance it. |
| `21612` | Virtual Pancakes | Artificial People | `data/amiga/v.toml` | The intro exits during V39 library initialization. Workbench supplies ASL 39.4, but the exact failing library call is still unconfirmed. |
| `24041` | Useless | Bleifrei | `data/amiga/u.toml` | The intended silent end screen is visible. The sampled display changes are too brief for the current gate. |
| `24871` | Moca | Floppy | `data/amiga/m.toml` | The mirrored executable exits during startup and looks for cybergraphics.library. Whether this build requires a CyberGraphX screen is unconfirmed. |
| `32603` | Bonometro | Syndrome | `data/amiga/b.toml` | Bonometro prints 'Font not available' and exits during startup. The archive bundles no fonts, but the specific missing font name has not been identified, so it is unconfirmed whether a release asset or a Workbench/third-party font is missing. |
| `41901` | Blurya | Phibrizzo | `data/amiga/b.toml` | Both native executables reach the same static white screen on A1200/060 KS3.1. The tested floppy boot also lacks animation. |
| `58981` | Amiga Ruled | Division Zero | `data/amiga/a.toml` | The bundled Div0-AmigaRuled launcher starts the loader. The 68060 stalls there, including with JIT disabled. |
| `78450` | GodsInTheGarden | PureLamers | `data/amiga/g.toml` | The native custom-chip launcher reaches screen selection and then goes black. Running the engine alone leaves out the production script. |
| `80314` | SAP2k4slide | ArtWay | `data/amiga/s.toml` | The stock 68060 preset remains below the activity threshold after launching the slideshow. A temporary interpreter run progressed farther with JIT disabled. |
| `84408` | In Memory Of... | PuReL4m3rs | `data/amiga/i.toml` | The bundled launcher reaches the screen-mode requester. After accepting a mode, the display stays black. |
| `84409` | Hello World | Pure Nooobz | `data/amiga/h.toml` | Hello_World/Hello_World runs mpega asynchronously (needs mpega.library, absent from the tested Workbench setup) and then '/' to ascend to the archive root for Karate, which fails because player.py mounts Hello_World/ as the HD root. |
| `89155` | Born Fat | Contraz | `data/amiga/b.toml` | Born Fat stalls before graphics on the tested 68020 and 68030 setups. Both 68060 presets report Guru 8000000B. |
| `137493` | resetkani Ascii | MarK | `data/amiga/r.toml` | The native resetkani launcher exits before drawing its artwork on the tested A1200 presets. The failing initialization step is unresolved. |
| `139680` | Evelyn | Megacz | `data/amiga/e.toml` | Evelyn is a short, silent CLI ASCII piece. It displays its artwork and exits before the gate's activity threshold. |
| `139681` | MOS 2 | MarK | `data/amiga/m.toml` | MOS 2 draws silent ASCII artwork in the CLI and exits normally on A1200. Its presentation finishes below the gate's activity threshold. |
| `139682` | KoWoDo | KoWoDo | `data/amiga/k.toml` | KoWoDo prints its ASCII picture and exits to the CLI. The brief, silent drawing does not meet the gate's activity threshold. |
| `139683` | eerk | Wayne | `data/amiga/e.toml` | The tested A500 launch traps. A1200/060 displays the ASCII piece normally, and the brief, silent CLI draw falls below the gate threshold. |
| `151388` | We Hate Flameduck | Cute | `data/amiga/w.toml` | The floppy boot shows the whole short intro on A1200/060. The gate's five-second sampling is seed-sensitive for this release. |
| `155226` | Chip Tuner | Unity | `data/amiga/c.toml` | Chip Tuner reaches a solid white screen on the 68060. The sampled PC and picture stay fixed while DMA remains enabled and causes an apparent gate pass. |
| `157948` | Feel Thirsty | PureLamers | `data/amiga/f.toml` | The AHI/DBM launcher reaches the screen-mode requester and then stays black. The rendering or audio initialization failure remains unresolved. |
| `158533` | Star Truk Cow do you really think you are | PureLamers | `data/amiga/s.toml` | The script starts Karate and reaches screen selection. The display stays black after the mode is accepted. |
| `158654` | Narium | GHH | `data/amiga/n.toml` | The native launcher reaches screen selection and then stalls at loading or black. The specific failure during initialization is unresolved. |
| `161443` | David Whittaker Music Ripper V1.0 | Direct | `data/amiga/d.toml` | The music ripper boots into its interactive scan menu. The gate does not count that quiet tool UI as demo activity. |
| `163664` | 4k Intro | Corky Inc. | `data/amiga/0-9.toml` | The displayed memory figure is part of the effect. The short OS-rendered sequence falls below the normal gate threshold. |
| `192619` | CLI-Scroller | Reality | `data/amiga/c.toml` | The CLI scroller displays its greetings and exits normally on A500. Its short silent output falls below the gate threshold. |
| `193434` | Birth Intro | Loctite | `data/amiga/b.toml` | The sample trace shows a short launch and return to AmigaDOS. The point at which the intended intro should start remains unresolved. |
| `193689` | Boot Intro | Random Access | `data/amiga/b.toml` | The Random Access animation plays briefly and exits to AmigaDOS. The stock player undersamples the short effect. |
| `208218` | Equinox BBS Intro - Spread Intro | Adept | `data/amiga/e.toml` | The OCS build draws the Equinox BBSTro title card. The tested inputs did not produce sustained activity for the gate. |
| `208566` | 3rd Day Graphics Searcher Manual - Small | Action Force | `data/amiga/0-9.toml` | The manual opens to its mouse-driven instruction screen. It remains below the gate’s activity threshold. |
| `209990` | BBSTro | Shades | `data/amiga/b.toml` | The mirrored BBSTro opens a silent BBS card on A500 and exits on left click. The card does not pass the activity gate. |
| `219080` | Diaper Pack Picture | Cyborx | `data/amiga/d.toml` | The picture opens correctly and is dismissed with the left mouse button. Its still screen falls below the activity gate. |
| `224642` | Brand New Intro | Idiosyncatris | `data/amiga/b.toml` | The mirrored intro never gets past the unpacking display on the tested boots. Some A500 memory layouts stop in a task-held requester. |
| `230482` | Alcatraz | Reality | `data/amiga/a.toml` | The short Reality intro draws and animates its title on A500. The stock gate does not count enough of the effect. |
| `230496` | Pinball Dreams | Reality | `data/amiga/p.toml` | A500 displays the short Pinball Dreams intro. The gate’s normal sampling misses enough of its activity to leave the entry unconfirmed. |
| `232316` | Message Center 6 Intro | Addonic | `data/amiga/m.toml` | The standalone Addonic intro silently returns to AmigaDOS. The tested media did not reveal a specific missing file or an alert. |
| `233741` | Boot-Intro | Analog | `data/amiga/b.toml` | The DMS contains a working short boot animation and no DOS filesystem. AmigaDOS asks for a disk after the animation hands control back. |
| `234712` | Booter | Axxess | `data/amiga/b.toml` | The Axxess title card opens and waits for a left click to exit. The static title does not satisfy the activity gate. |
| `238407` | Cool Stuff Bootintro | Bloodsuckers | `data/amiga/c.toml` | The title displays and exits within a short window. It remains below the gate's activity threshold at the standard cadence. |
| `240352` | The Boot | Delight | `data/amiga/t.toml` | The boot utility opens its interactive command menu. The current gate does not recognise the static menu as active playback. |
| `242772` | Dynamite Fonts 3 Intro | End of Century 1999 | `data/amiga/d.toml` | The 1 MB warning is printed before the overlay loads. Even with 2 MB chip the overlay only briefly takes over the display and returns to AmigaDOS. |
| `243482` | Los Endos BBS | Faith | `data/amiga/l.toml` | The BBS panel renders, then remains still and silent. The player does not get enough activity to pass it. |
| `246001` | 3D Demo 1 | High Quality Crackings | `data/amiga/0-9.toml` | The wireframe effect runs and settles on a still grid. Current player runs fall below eight activity samples and stay crash-free. |
| `246976` | WinTunnel | Inikep | `data/amiga/w.toml` | The A500 gets a task-held requester. AGA presets get past that failure but show no sustained playback. |
| `249260` | Aflyseren | Loonies | `data/amiga/a.toml` | The HD replay can reach the intended credits, but the quiet screen gives too little activity for a verified gate pass. |
| `253329` | Banana BBS Intro | Paradise | `data/amiga/b.toml` | The intro displays a Paradise logo and settles on a simulated BBS login. Input trials left the terminal unchanged and the player scored only the opening activity. |
| `254527` | Promax Intro 1 | Atomic Team | `data/amiga/p.toml` | A 2 MB chip A500 displays the Promax logo on HD. The still, silent frame falls below the gate threshold. |
| `256434` | Lamekill | Route 66 | `data/amiga/l.toml` | The production reaches its still image on an A500. The display is silent and falls below the player's activity threshold. |
| `257105` | Another Compact - menu | Scoopex | `data/amiga/a.toml` | The Scoopex menu is visible. Its advertised game files are absent, and the menu itself supplies too little activity for the gate. |
| `258781` | Assembly Votedisk | Sonic | `data/amiga/a.toml` | Stock A500 fails to allocate enough memory for the executable. Larger-memory presets still did not produce a passing launch from this mirror. |
| `259718` | Mini Micro Intro | Supreme | `data/amiga/m.toml` | The animation runs visibly. Its silent display changes do not meet the normal gate's activity requirement. |
| `262728` | Hollywood Poker | The Visitors | `data/amiga/h.toml` | The short crack panel renders and an LMB exits it cleanly. The standalone download offers too little activity to pass the gate. |
| `269711` | Sledge Hammer 10 Bootintro | Absolute! | `data/amiga/s.toml` | The raw boot code plays when wrapped in a valid boot block. The mirrored 1,012-byte member cannot be selected as a floppy by the current player. |
| `292543` | The Martini Effect | FLEX | `data/amiga/t.toml` | The 68060 setup reaches custom copper and audio activity, but the captured demo picture remains black after loading. Both Kickstart variants give the same display failure. |
| `307531` | Ukramiga 32b | Nosferatu | `data/amiga/u.toml` | The bootblock renders the intended Ukrainian flag. Its still, silent display does not meet the current activity threshold. |
| `307966` | Zitrax +1 | Crack Band Crew | `data/amiga/z.toml` | The mirror contains the small trainer executable. Its game-dependent behavior could not be demonstrated by booting it on its own. |
| `307967` | Intro | Crack Band Crew | `data/amiga/i.toml` | The short silent intro plays visibly on the tested hardware. The best five-second runs have seven of the eight samples required for a full-length verdict. |
| `326330` | Zdzich | Roger / Kylo / Booshman | `data/amiga/z.toml` | The slideshow plays when its directory is copied to RAM:Zdzich before ScalaMMPlayer starts. The packaged launcher and current entry fields do not perform that staging. |
| `342664` | R-Type Demo | Starlight | `data/amiga/r.toml` | The stock A500 renders the silent text. The tested hardware changes either retain the liveness shortfall or crash. |
| `372606` | Dead Ahead | Ephidrena / FLEX | `data/amiga/d.toml` | Reports missing data/intro.txt (non-fatal CLI greets banner) on a1200_060_ks31 and stays black after loading, matching the same FLEX demo-060 black-screen issue seen in The Martini Effect. |
| `386129` | Stunt Car Racer | Freestyles | `data/amiga/s.toml` | The small crack intro depacks and displays its title panel on A500 HD. The captured display is static and has too little activity to pass the gate. |
| `393004` | Fireworks! | Losso | `data/amiga/f.toml` | The intended short window effect is visible on the author’s specified A500 setup. Its sampled activity falls below the gate threshold. |
| `393535` | Simple Bootblock | Chili | `data/amiga/s.toml` | The bootblock renders its striped title and holds it indefinitely. The standard sampling cadence sees only the final picture and rejects the still display. |
| `394286` | Outsider | Outsiders | `data/amiga/o.toml` | Use the included outsider launcher to see the logo. The short silent sequence returns cleanly, with too few changing frames to pass the current gate. |

## Broken (`result = "broken"`) (70)

Productions with corrupt executables/archives/ADFs, `60 FE` self-loops, missing release assets, or unrecoverable crashes during startup across tested Amiga configurations.

| ID | Title | Group | File | Why it doesn't work |
|---:|---|---|---|---|
| `353` | Simcity BBS Intro | — | `data/amiga/s.toml` | The mirrored executable branches to itself at its entry point. It remains in the AmigaDOS screen on both HD and floppy. |
| `2020` | Megademo | Budbrain | `data/amiga/m.toml` | The player can reinsert disk 1 and resume the movie loader. The tested timing did not confirm disk 2 loading before the return swap. |
| `8125` | Nebula | Dual Crew Shining | `data/amiga/n.toml` | its readme names an A1200 with a 68030 and 8 MB; the CPU halts at 110 s on a 68030 and a 68060, and on a 68020 it is dead in ROM from 118 s |
| `10348` | Smoker | Anarchy | `data/amiga/s.toml` | The A500 HD trace records alert $00000025 at about 31 s. The same Guru appears by 40 s when booting the generated floppy. |
| `18479` | Data World 2 | Infect | `data/amiga/d.toml` | The mirrored first archive supplies the player, scripts and music. The YAFA animations and transitions the scripts need are in missing continuation archives. |
| `19413` | The Katto Demo | Kiki Productions | `data/amiga/t.toml` | StartMe asks START or ABOUT with RequestChoice, which the player has not, and then runs 1.party to 4.party; 1.party alone spins on a white screen from 172 s |
| `31678` | Jaded Lights | JazzCat | `data/amiga/j.toml` | corrupt HUNK executable: invalid hunk 0x65786500 at 21492 (Error code 121) |
| `63622` | Mime! | Silicon | `data/amiga/m.toml` | the CPU halts at 35 s on a 68030 and a 68060, with Mime!_030.exe and Mime!_060.exe; on a 68020 its own error screen says illegal instruction at 45 s |
| `70419` | Megademo | Balloons | `data/amiga/m.toml` | Disk A stalls on a blank screen on the default A500 and double-faults at about 27 s on the 1 MB A500. Both DMS archives pass their integrity test. |
| `94349` | Ubehageligt Død Tetris | Blueberry | `data/amiga/u.toml` | The mirrored compo pack has two placeholders for Blueberry's entry and no runnable executable for it. |
| `167658` | HAM Magic | Deathstar | `data/amiga/h.toml` | DEATHSTAR-HamMagicLoad tries to Open('hammagic') without checking for failure, then reads into $34000 and jumps to $34020. Because the mirrored archive renamed the payload to DEATHSTAR-Hammagic, Open() fails and jumping to uninitialized memory traps with alert:00000004. |
| `172978` | Fluffy Bunny Thank You Dinner | Gazzmaniac | `data/amiga/f.toml` | corrupt ADF: root block 880 is all zeros (Invalid Root Block) |
| `178955` | Des-Bill | Kiki Productions | `data/amiga/d.toml` | its start script shows the demo and the slides with Echo, Wait, SetPatch and its own viewers; played, the shell window stays empty. MorphY.Exe alone is the last of the chain |
| `194065` | BBSTro | Aussie Alliance | `data/amiga/b.toml` | The mirrored BBSTro faults or fails to draw its content on the tested machines. The bare 512K run stays black despite a positive automatic activity score. |
| `198501` | Access Denied | Abyss | `data/amiga/a.toml` | corrupt HUNK executable: 197 CR bytes stripped inside HUNK_CODE (ASCII transfer damage) |
| `199290` | Ship Trip | Los Angeles Lamers | `data/amiga/s.toml` | corrupt HUNK executable: misaligned HUNK_END at 668 (bad loadfile hunk) |
| `199293` | Topmodell | Los Angeles Lamers | `data/amiga/t.toml` | corrupt HUNK executable: invalid hunk 0x00406502 at 12312 (bad loadfile hunk) |
| `202824` | Driftwood | Almagest | `data/amiga/d.toml` | The mirrored LHA truncates seven asset filenames at the dot. Restoring their .cnk suffixes lets the demo play on an emulated A1200/030 or A1200/060. |
| `203703` | BBStro | Laban | `data/amiga/b.toml` | BBStro overwrites the first instruction of its own VBlank wait, causing a visible Line-F failure shortly after launch. |
| `212947` | BillyBones Compact | LSD | `data/amiga/b.toml` | The HD executable raises an address-error Guru on A500 and A1200. The generated floppy double-faults about 11 s after power-on on the 512 KB Kickstart 1.2 A500. |
| `213881` | Razor Party Demo | Scientific Cracking Team | `data/amiga/r.toml` | SCT-Demo88 raises address-error Guru $00000003 on the A500 from HD and Line-F alert $8000000B on the A1200. The generated A500 floppy stops at a task-held requester. |
| `214310` | New Demo | Falcon Team | `data/amiga/n.toml` | The Falcon Team demo fails before playback. A500 shows a task-held requester and A1200 shows Software Failure 80000005. |
| `215968` | Franz Fonts Disk | Digitech / The Knight Hawks / Italian Bad Boys | `data/amiga/f.toml` | The standalone IBBintro faults during A500 startup and never reaches the fonts intro on A1200 KS3.1. |
| `216695` | Sine Intro | Miracle / Rebels | `data/amiga/s.toml` | The intro triggers an address-error Guru on the A500. With 512 KB and Kickstart 1.2 it repeatedly reboots, and the generated A500 floppy also fails with $00000003. |
| `218092` | Remarkable Intro | The Outrunners | `data/amiga/r.toml` | The original disk fails after the boot/loading sequence. A500 reaches a Guru and A1200 KS3.1 stops with a line-F failure in the loader. |
| `218721` | Resident 2 Intro | Angelica | `data/amiga/r.toml` | The mirrored Resident 2 executable fails before playback. It triggers task-held on A500 and CPU faults on the tested A1200 configurations. |
| `220863` | The -Under New Management- BBS Intro | Alliance | `data/amiga/t.toml` | The mirrored executable starts with an unconditional self-branch and never reaches the BBSTro code. |
| `222990` | Demo | Taurus 1 | `data/amiga/d.toml` | The mirrored demo aborts after unpacking and returns code 3248. The transient stripes are the loader output. |
| `223510` | Keep Cool | German Spreading Crew | `data/amiga/k.toml` | The archive includes the picture and sound assets. Startup aborts when OpenDiskFont cannot find `tempfont.font` size 10, and the A500 shows a task-held requester. |
| `225081` | Borntro | Ball | `data/amiga/b.toml` | Borntro repeatedly reboots on the 512 KB Kickstart 1.2 A500, with the second reset visible by 25 s. On the Kickstart 1.3 A500, the sweep instead recorded address-error alert $00000003. |
| `225207` | It Takes a Nation of Millions to Hold Us Back Part 2 | New Style Inc | `data/amiga/i.toml` | The bundled starter jumps into a fixed memory address and faults when booted from this package. The direct demo2 launch also fails to reach the demo. |
| `226912` | The Simpsons | Sorehead | `data/amiga/t.toml` | incomplete ADF: startup-sequence invokes absent simpsons.exe |
| `227326` | Rulez | Brygada RR | `data/amiga/r.toml` | Rulez displays both joke cards, then reboots and replays them on the A1200. The supplied script refers to a reboot, and the generated floppy also showed a Software Failure during a later cycle. |
| `228726` | Knight Rider Demo 1 | Knightrider | `data/amiga/k.toml` | Knightrider aborts during startup when OpenDiskFont cannot find `ruby.font` size 8. The standalone download also omits `halfzap.font` and `zap-6.font`. |
| `230006` | New Stuff | The Guide | `data/amiga/n.toml` | The mirrored New Stuff executable exits to the CLI with return code 20 without showing the intro. |
| `232036` | C.O.W.'S (In Color) | Accession | `data/amiga/c.toml` | An invalid message-port list pointer causes a 68000 address error before any production graphics or music appear. |
| `232798` | Psychedelic Dreams | Titanics | `data/amiga/p.toml` | The mirrored Psychedelic Dreams executable starts in a self-branch and cannot enter the unpacker. |
| `233576` | Amazing Pack 53 Menu | Amaze | `data/amiga/a.toml` | broken executable: HUNK_CODE starts with 60 FE (unconditional BRA.S self loop) |
| `234201` | Da Madman's Return 28 - Menu | Anarchy | `data/amiga/d.toml` | broken executable: HUNK_CODE starts with 60 FE (unconditional BRA.S self loop) |
| `235191` | Party Demodisk | The Arcadia Team | `data/amiga/p.toml` | The mirror has three loose members of the four-part pack. The complete Party Demodisk and Later On cannot be selected from this production folder. |
| `241873` | Boot Intro '89 | Dual Crew | `data/amiga/b.toml` | The mirrored Boot89 writes its animation tables beyond the allocated hunk. Starting the animation with the left mouse button gives a task-held requester on A500. |
| `242614` | Psychic - secret part | Effect | `data/amiga/p.toml` | corrupt HUNK executable: invalid hunk 0x00000000 at 160928 (HUNK_RELOC32 misaligned) |
| `244261` | An Intro | Focus Design | `data/amiga/a.toml` | broken executable: HUNK_CODE starts with 60 FE (unconditional BRA.S self loop) |
| `245072` | The XXX Intro | Grasshopper Developments | `data/amiga/t.toml` | corrupt HUNK executable: invalid trailer hunk 0x00000001 at 311380 (Error code 121) |
| `247684` | Great Import as Usual | Katharsis | `data/amiga/g.toml` | The floppy asks to reinstall the original system-configuration and reboot. The mirror supplies only the executable. |
| `247702` | Very Angry | Katharsis | `data/amiga/v.toml` | The floppy asks to reinstall the original system-configuration and reboot. The mirror supplies only the executable. |
| `247892` | Kotka | Ksylitol | `data/amiga/k.toml` | The Avesoft EasyDemo control file references sys:logo, which is missing from the archive. The supplied loader fails and returns to AmigaDOS. |
| `248931` | Place To Be | Legend | `data/amiga/p.toml` | corrupt HUNK executable: HUNK_CODE 4 bytes short, missing HUNK_END |
| `249190` | Packoide | Liquid | `data/amiga/p.toml` | corrupt HUNK executable: final HUNK_END zeroed at 23468 (Error code 121) |
| `250132` | Jurassic Love - Jurassic Pack 8 Intro | Mankind | `data/amiga/j.toml` | The NAS archive includes `stoldata/s` with the Jurassic Pack 8 launcher. The A1200/060 launch reaches a screen-mode requester, and the tested input did not start the intro. |
| `250445` | Cooperation Demo | Vortex 42 / Megaforce | `data/amiga/c.toml` | explicitly tagged (broken); Software Failure #80000004 / task held on all tested presets |
| `252056` | Intro | New Wave | `data/amiga/i.toml` | The intro prints “Yo, Dude!!!”, then asks for scroll.text. The incomplete mirror contains only the executable. |
| `252140` | Copy Party in Fredius Home '94 | Nivel 7 | `data/amiga/c.toml` | The 512K boot cannot load the file and OCS/030 boots hit guest alerts. The 68060 HD boot shows corrupted raster output and aborts before the gate finishes. |
| `253357` | Magical Zone 1 Menu | Paradise | `data/amiga/m.toml` | The only executable branches to itself at entry, before its unpacker. The original menu never starts from this copy. |
| `253819` | Zoom | Phenomena | `data/amiga/z.toml` | The AMOS executable references df0:3dobj and the mirror contains only the executable. Both HD and a single-file generated floppy leave the program without that asset. |
| `254332` | Outer Limits 5 Intro | Polaris | `data/amiga/o.toml` | The intro requires the external packed module mod.{^} rising sun {^}.pp before starting. That module is absent from the mirror. |
| `254578` | Commodore Show Intro | Prophecy | `data/amiga/c.toml` | The tested Kickstart 1.2 HD launches stop on a task-held requester, including the bare 512K setup. The bare 512K floppy route also reproduces the requester. |
| `254605` | Hip-Hop Pack 10 Intro | Prologic | `data/amiga/h.toml` | The mirrored executable is the main part and calls helper code at $2F000. The loader that fills that address is absent. |
| `258638` | Equalogo | Slipstream | `data/amiga/e.toml` | The display shows raster stripes before the task-held requester. The A500-family HD and floppy trials reproduce that startup failure. |
| `261947` | Mind Funk Preview | The Electronic Knights | `data/amiga/m.toml` | The mirrored original enters an infinite branch at its first instruction. The packed preview code follows but is unreachable. |
| `262870` | GCS Revival | The Special Brothers | `data/amiga/g.toml` | TSB-Revival stops at a Software error – task held requester about 20–25 s after power-on on the tested A500 presets. The generated A500 floppy also stops at the same requester. |
| `263192` | Another BBS Intro | Tragedy | `data/amiga/a.toml` | An invalid return address triggers a 68000 address error during startup, with a garbled display followed by a visible Guru. |
| `263464` | McDisk 4 Spread Intro | Tristar and Red Sector Inc. | `data/amiga/m.toml` | The executable is stuck at a self-branch at its entry point. The McDisk intro code is unreachable in the mirrored copy. |
| `263683` | Wizax's Demo | Trilogy | `data/amiga/w.toml` | explicitly tagged [b]; Software Failure #80000004 / task held on all tested presets |
| `311015` | Lametro | Fuck | `data/amiga/l.toml` | The executable loops at the first instruction of its loader. The remaining hunks are never entered. |
| `312850` | Lissajou | The Power Boys | `data/amiga/l.toml` | The unpacked demo requests df0:data/bob. A generated floppy with only the executable still lacks the required data file. |
| `342057` | AmigaMeeting-Demo | Xymox Project | `data/amiga/a.toml` | corrupt HUNK executable: invalid hunk 0x1e541f2a at 32384 (bad loadfile hunk) |
| `358489` | Bane Swap Intro | Whelpz | `data/amiga/b.toml` | Whelpz-BaneSwap stops at a task-held requester on the A500, from either HD or the generated floppy. A1200 Kickstart 3.1 also fails during startup. |
| `370107` | fioniadata-partyscroller2025 | — | `data/amiga/f.toml` | corrupt HUNK executable: truncated before final HUNK_END (duplicate of 370108) |
| `370108` | Fioniadata-partyscroller2025 | Proton | `data/amiga/f.toml` | corrupt HUNK executable: truncated before final HUNK_END (duplicate of 370107) |

## Crashes Later (`result = "crashes-later"`) (26)

Productions that boot and display demo content partway before halting, Guruing, or freezing.

| ID | Title | Group | Machine | File | Why it doesn't work |
|---:|---|---|---|---|---|
| `5317` | Kefmania | Cult | `a500_1mb_chip` | `data/amiga/k.toml` | Line-F alert after the Jelly Keftale announcement, followed by a reset and an idle Disk II title. |
| `18873` | Virtual | Skahn-X | `a500` | `data/amiga/v.toml` | a1200_ks31 stays white with audio after ~170s. a1200_060_ks31 shows Software Failure #80000005 at ~70s. |
| `39707` | Automatikk For The People | Madwizards | `a1200_030` | `data/amiga/a.toml` | The CPU halts at 393.3 s with the closing MaWi card still displayed. The ending trace recorded no reset. |
| `45794` | Eclipse | Madwizards | `a500` | `data/amiga/e.toml` | Eclipse plays through its opening effects, then the vortex stops changing around 110 seconds. Paula DMA stays active after visible progress stops. |
| `45906` | Y | iq2000 / Nevermind | `a500` | `data/amiga/y.toml` | a1200_060_ks31 plays several scenes, then alerts #80000004 and reboots at ~155s. |
| `56214` | Agitation! | Team PowerAmiga | `a500` | `data/amiga/a.toml` | Requires AHI and mpega.library. Plays silently and halts at ~232s on both 68060 presets. |
| `63791` | Wicked Sensation | Masque | `a500` | `data/amiga/w.toml` | after the swap part B stops on its own error screen: 'ILLEGAL OPCODE' at 159 s on an A500, 'CHK EXCEPTION' at 180 s on an A1200 |
| `64105` | Manure | 3 Amigos | `a1200_030` | `data/amiga/m.toml` | Manure halts during soundtrack sample rendering. On the A1200/030, Amiberry reports an unmapped instruction fetch at about 100 s from HD and 94 s from the generated floppy. |
| `74733` | SunStone | Half Brains Team | `a500` | `data/amiga/s.toml` | Disk A raises address-error Guru $00000003 around 270 s after the wrapped-vectors card. The scheduled disk-B swap in the fresh replays only loaded it after the reset. |
| `89547` | Artificial Paradise | New Generation Crew | `a1200` | `data/amiga/a.toml` | black screen and a tight loop from 172 s with disk B in DF1; with one drive the screen is noise from 35 s |
| `92148` | A Little Dentro aka Chimay | Alliance Design / Quartex | `a500` | `data/amiga/a.toml` | Corrupted Quartex scroller, reset and CPU double fault around 395s. |
| `148840` | Instinct | C-Lous | `a1200` | `data/amiga/i.toml` | Instinct.Exe calls Anim.exe, which is in a second archive the download lacks: 'object not found' at 63 s |
| `151386` | Impact | Moons | `a1200_060` | `data/amiga/i.toml` | its readme asks for a 68040 with FPU; frozen on a plasma frame from 88 s on a 68030 and a 68060, a left click changes nothing |
| `181975` | NetHed | Embassy | `a500` | `data/amiga/n.toml` | Plays the checkerboard effect with audio, then halts at ~34–35s on a1200_030 and a1200_ks31. |
| `223649` | Hipnosis | Dream's Day | `a1200_060` | `data/amiga/h.toml` | Hipnosis reaches the title and credits, then raises illegal-instruction alert $80000004 at about 115 s. The A1200/060 floppy can reboot into the intro and hit the same failure again. |
| `223652` | Rot2-1 | Dream's Day | `a500` | `data/amiga/r.toml` | A1200 KS3.1 shows animated water/plasma, then Software Failure 80000004 at 50–60 s on 020 and 060. |
| `225442` | Megademo | Design House | `a500_ks12_512k` | `data/amiga/m.toml` | The A500 with Kickstart 1.3 and 512 KB double-faults at 96.4 s while loading after the green-frame scroller. The Kickstart 1.2 preset sometimes goes silent at the same transition and can continue with a different seed. |
| `229715` | First Demo | Amiga Industries | `a500_512k` | `data/amiga/f.toml` | The chip-only preset restores the display, but a Guru interrupts the greetings scroller. |
| `237537` | Garbage Faktory | Contraz | `a500` | `data/amiga/g.toml` | Crashes at ~100s on a1200_060 (#80000004) and a1200_060_ks31 (#80000006). |
| `242098` | My Mama Is a Vampire | Duplo | `a1200_030` | `data/amiga/m.toml` | plays two parts with disk B in DF1, then a blank grey screen and silence from 355 s; with one drive it waits from 100 s, and on a 68020 it crashes at 50 s |
| `244841` | Unswerving | Gods | `a500` | `data/amiga/u.toml` | A1200/060 KS3.1 floppy shows the Unswerving title and 3D scenes, then halts at 43 s. A1200/030 floppy also halts. |
| `254258` | Vittuliukaste -Vittu, pakko kai tää on julkasta ku tuli tehtyä- | Poro | `a1200_030` | `data/amiga/v.toml` | Use a1200_030 to reach the ending text, with crashes-later for the confirmed divide-by-zero. |
| `262349` | Motala Party Demo | The Gang | `a500_512k` | `data/amiga/m.toml` | Illegal-instruction Guru after The Gang scroller blanks. |
| `263299` | Mega-Demo | Treacl | `a500` | `data/amiga/m.toml` | Disk A boots and the A-to-B swap can load. The timed B-to-C transition hits alert 00000004 before disk C loads. |
| `263553` | Cubic Dream | Tristar and Red Sector Inc. | `a500` | `data/amiga/c.toml` | Both stock A1200 and a1200_030 reach the dragon crest, then raise #8000000a by ~45s. |
| `393412` | Project W | The Planet of Leather Moomins | `a500` | `data/amiga/p.toml` | The generated floppy plays on the 68030 but ends in alert 0100000F. The stock 68060 floppy boots fail earlier with alert 8000000B. |

## Unsupported (`result = "unsupported"`) (25)

Productions requiring hardware, OS/RTG/audio subsystems, third-party libraries/fonts, or launcher capabilities not present in the current headless Amiberry setup.

| ID | Title | Group | File | Why it doesn't work |
|---:|---|---|---|---|
| `2873` | Vintage hardcore fuck | Team Karbis | `data/amiga/v.toml` | This Scala project needs a Scala runtime and its mounted media. The file named 8f is a font bitmap. |
| `17994` | Heat | Stone Arts | `data/amiga/h.toml` | Confirmed: standalone StoneArts-Heat40k (37,924 bytes, HUNK) is hidden by MAX_VARIANTS=3; passes full 180s gate when cap is raised in memory. |
| `18194` | Japani | Kanisteri | `data/amiga/j.toml` | Japani plays when launched from `a96-kani.lha`, which contains all four AMOS banks. The player cannot distinguish the complete archive from the standalone `japani.exe` using the available metadata fields. |
| `23772` | Violent Dumb (The Demo) | Mankind | `data/amiga/v.toml` | requires PowerPC / WarpOS (powerpc.library) |
| `24867` | Velocity | Creative Minds | `data/amiga/v.toml` | requires PowerPC / PowerUP and CyberGraphX RTG (ELF e_machine=0x14) |
| `51661` | Paradise | Universe | `data/amiga/p.toml` | requires CyberGraphX V4 320x200 16-bit RTG and AHI V4 |
| `61264` | Flow | Kangooroo | `data/amiga/f.toml` | requires PowerPC board (powerpc.library) |
| `92793` | Volta10000 | Mankind | `data/amiga/v.toml` | The mirrored Volta10000 build looks for WarpOS powerpc.library at startup. The tested Amiberry build and machine presets are 68k-only. |
| `147101` | Megademo | Mirage | `data/amiga/m.toml` | WHDLoad-only release (Prime90.Slave + RawDIC Disk.1; no bootable disk) |
| `156024` | Booring Trip | Fresh | `data/amiga/b.toml` | requires PowerPC / WarpOS (powerpc.library, chunkyppc.library) |
| `197374` | Virus Boot | Random Access | `data/amiga/v.toml` | The effect runs from the embedded boot block. The player launches the mirrored file as an AmigaDOS executable and cannot select the boot block within it. |
| `211377` | Collection 12 Intro | Rigor Mortis | `data/amiga/c.toml` | The standalone rip fails without its disk context. The identical executable runs from Humanoids Compact Disk 56, which is mirrored under Demozoo 246475. |
| `211379` | Collection 30 Intro | Rigor Mortis | `data/amiga/c.toml` | The standalone rip fails without its disk context. The same file plays from Shape-Pack 11, mirrored under Demozoo 206886. |
| `213258` | Retro | LSD | `data/amiga/r.toml` | The demo opens itself by the hardcoded name retro.lsd. The mirror calls it LSD-Retro, and the current player has no filename remapping field. |
| `222644` | Millenium | Venom | `data/amiga/m.toml` | The AMOS demo requires standard Workbench diamond.font bitmaps (diamond/12, diamond/20), which are missing from our a1200.boot Fonts drawer. |
| `227719` | Jas 666Mhz | Knorr Productions / Modula / Agnostick System | `data/amiga/j.toml` | The AMOS demo runs with its files staged at RAM:demo. The player currently has no field to perform that copy before launch. |
| `228133` | Trick or Treat | Prophecy | `data/amiga/t.toml` | The launcher expects the archive at DH1:demos/halloween. That directory layout plays cleanly in a scratch boot and cannot be staged using the current metadata fields. |
| `231987` | The Very First | Academy | `data/amiga/t.toml` | The disk startup needs write access, which the stock floppy player disables. A writable copy gets past the requester, with the final display still blue. |
| `234142` | Insipid Injection | Anathema | `data/amiga/i.toml` | The original disk plays on a 68000 ECS machine with Kickstart 2.04 and 2 MB chip RAM. The player has no preset for that configuration. |
| `242751` | Aphex | End of Century 1999 | `data/amiga/a.toml` | The standalone overlay exits after its release banner. The identical executable plays from Magic Pack 089, which is mirrored under Demozoo 230365. |
| `242768` | Neuron-137 (Dentro 2) | End of Century 1999 | `data/amiga/n.toml` | The standalone overlay exits after its release banner. File 2 plays from the separate Magic Pack 089 mirror. |
| `250135` | Pro Gear Spectacular | Mankind | `data/amiga/p.toml` | requires PowerPC / WarpOS (powerpc.library) |
| `275131` | 10print - the Amiga version | Amix | `data/amiga/0-9.toml` | The program calls a ROM-specific PutStr address. The shipped A1200 Kickstart 3.1 preset reaches the shell, then fails with a line-F alert when 10print is entered. |
| `313091` | Eighteen | Triad | `data/amiga/e.toml` | requires Vampire V4 Standalone (Apollo 68080 / SAGA) |
| `385265` | What Might Have Been | Wrangler | `data/amiga/w.toml` | requires AA3000/AA3000+ DSP3210 coprocessor |

## Unexported NAS `unpack-error` Archives (20)

Of the original 48 `unpack-error` entries in `tools/amiga/scene.db`, 28 unpacked cleanly today and were swept/exported as working entries. The remaining 20 are listed below:

| ID | Title | Archive | Status | Technical reason |
|---:|---|---|---|---|
| `7240` | X - The Unknown | `g95_lcs.lha` | `corrupt` | Confirmed corrupt LHa (magic 22092d6c68352d, size 419416): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. |
| `7669` | Abnormal Activity | `vef-aa02.lha` | `recoverable` | Archive is recoverable with 7zz x (rc=0, 6 files), but media.py STILL FAILS: unar fails on File_Id.dIZ, and media.py's lha xqfw fallback ALSO fails (rc=1) on 0-byte trailing-slash entry '\|\|DK?RULES\|\|/' (Codex only ran lha t, not lha x). Note also that the payload is an MPEG video (ABnormal_Activity-02.MPG), not an Amiga executable. |
| `9322` | Pure Motion | `lsd-pm1.lha` | `recoverable` | Confirmed recoverable via selective extraction: outer archive has */* vs /* collision so unar, lha x, and 7zz x all fail full extraction (media.py fails today). Selective 7zz x of LSD-PM01.LHA followed by 7zz x -tlzh succeeds cleanly (18 files). |
| `18743` | Voila | `wrd-voi.lha` | `recoverable` | Confirmed recoverable via selective extraction: unar fails on phr33·ph1b3r and /*, while lha x and 7zz x also fail full extraction on the */* vs /* path collision (media.py fails today). |
| `20240` | mEGGa+symPOSEium | `crx-ms98.lzx` | `recoverable` | Confirmed recoverable: LHa (-lh5-) mislabeled as .lzx. Both lha xqfw and 7zz x extract all 4 files cleanly (rc=0). media.py fails today only because its lha fallback is gated on .lha/.lzh suffix instead of LHa magic. |
| `27968` | Audiosonic | `gds-as4.lha` | `recoverable` | Archive is recoverable with 7zz x (rc=0, 21 files), but media.py STILL FAILS: unar fails on FILE_ID.DIZ and AD0JU, and media.py's lha xqfw fallback ALSO fails (rc=1) on 'gds-as4.lha/[sNAKE&dELBOY]/.' (Codex only ran lha t, not lha x). |
| `28712` | Herb | `herb_new.lha` | `recoverable` | DISPUTED explanation: Codex claimed 'the original extraction failure remains unconfirmed' (having only run test-only lsar -t / lha t / 7zz t). In reality, full extraction reproducibly FAILS in unar, lha x, AND 7zz x (and media.py) because '«S·o·A»' is a 0-byte regular file (-lh0-) followed by '«S·o·A»/The Home of Smurfs' and '«S·o·A»/Schlumpfhausen' (file-vs-directory collision, errno=20 Not a directory). Archive is still recoverable via selective extraction skipping the colliding BBS ad. |
| `30551` | Sejm | `psb-sejm.lha` | `corrupt` | Confirmed corrupt LHa (magic 21d42d6c68352d, size 1281365): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. |
| `32540` | Frontier | `frontier.lha` | `corrupt` | Confirmed corrupt LHa (magic 27832d6c68302d, size 605588): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. |
| `32615` | Stressless | `stress.lzx` | `corrupt` | Confirmed corrupt Amiga LZX (magic 4c5a5800, size 124266727): lsar -t fails (rc=1); media.py fails. |
| `34654` | Vertical Toroids & Horizontal Cycloidz | `toroids.lha` | `corrupt` | Confirmed corrupt LHa (magic 223a2d6c68352d, size 1796015): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. |
| `35338` | Second Chance | `3le_sch.lha` | `corrupt` | Confirmed corrupt LHa (magic 3b212d6c68302d, size 350058): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. Selective 7zz t on 3le_secondchance/* passes (rc=0, 2 files) as Codex noted. |
| `40898` | Video Meliora | `vnt-vm.lha` | `corrupt` | Confirmed corrupt LHa (magic 19942d6c68642d, size 4160936): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. |
| `50956` | Promotion | `Apt-prm` | `recoverable` | Confirmed recoverable: outer apt-prm.lha unpacks cleanly, and inner extensionless LHa 'Apt-prm' unpacks cleanly with both lha xqfw and 7zz x -tlzh (rc=0, 4 files). media.py fails today only because its lha fallback is gated on .lha/.lzh suffix. |
| `58651` | Das Omen | `dasomen.lzx` | `corrupt` | Confirmed corrupt Amiga LZX (magic 4c5a5800, size 77590675): lsar -t fails (rc=1); media.py fails. |
| `60956` | Liquidize It | `liquidize_it_amiga.zip` | `html-error-page` | Confirmed html-error-page: NAS directory 060/60956/ is empty; state.sqlite link_state records status='blocked', reason='HTML landing page, not the file - needs a per-host scraper' for http://cosine.org.uk/files/other/liquidize_it_amiga.zip. media.py returns no-bootable-media. |
| `173722` | Amiga Navsegda | `rampage-amiga_forever.zip` | `unsupported-format` | Confirmed unsupported-format in Python zipfile/media.py: ZIP method 9 (Deflate64); Python zipfile raises NotImplementedError and media.py fails with unpack-error:NotImplementedError, while unzip -t and 7zz t both pass (rc=0). Recoverable if media.py falls back to unzip/7zz. |
| `177985` | Gerp 2018 Invitro | `trknat-gerp2018invitation.lha` | `corrupt` | Confirmed corrupt LHa (magic 332b2d6c68302d, size 8192): lha t rc=1, 7zz t rc=2, lsar -t rc=1; media.py fails. |
| `217887` | Metal Compression | `INTRYX-MetalCompression.lha` | `recoverable` | Archive is recoverable with 7zz x (rc=0, 13 files), but media.py STILL FAILS: unar fails on intryx.files/greetings_part, and media.py's lha xqfw fallback ALSO fails (rc=1) on 0-byte trailing-slash entry 'c/' (Codex only ran lha t, not lha x). |
| `258789` | Five - 5th Anniversary Intro | `Sonic-5Years.lha` | `recoverable` | Archive is recoverable with 7zz x (rc=0, 10 files), but media.py STILL FAILS: unar fails on S/cometogether.txt and S/startup-sequence, and media.py's lha xqfw fallback ALSO fails (rc=1) on 0-byte trailing-slash entry '.happy_birthday_sonik!./' (Codex only ran lha t, not lha x). |

## Remaining `gate_error` Working Entries (9)

Entries currently filed without `result` in `data/amiga/*.toml` that still have a `gate_error` record in `tools/amiga/scene.db`:

| ID | Title | File | Gate error |
|---:|---|---|---|
| `22686` | b.us | `data/amiga/b.toml` | no media: no-bootable-media |
| `137864` | First Intro | `data/amiga/f.toml` | no media: no-bootable-media |
| `205858` | A New Intro | `data/amiga/a.toml` | no media: no-bootable-media |
| `234280` | Sub.l #$7f,d1 | `data/amiga/s.toml` | no media: no-bootable-media |
| `249900` | New Intro | `data/amiga/n.toml` | no media: no-bootable-media |
| `257712` | How About the Future | `data/amiga/h.toml` | no media: no-bootable-media |
| `323767` | New Intro | `data/amiga/n.toml` | no media: no-bootable-media |
| `333254` | Eternal Madness | `data/amiga/e.toml` | boot 'hd' and run 'Eternal Madness' fits none of the download's variants, and not all of it gave one: DIGITAL_DREAMS-EtnMad-A.DMS + DIGITAL_DREAMS-EtnMad-B.DMS: no other hd to run it from |
| `380333` | Blastromiga | `data/amiga/b.toml` | an entry with no boot, disks or run fits none of the download's variants |
