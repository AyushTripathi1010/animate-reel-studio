# Reel Studio catalog (version fa1339)

Use only these values. Anything else is replaced by the nearest value or dropped. Values marked *planned* are accepted and drawn with a fallback until that engine stage.

## Characters (existing: use their ids, never redefine them)

- [Arjun](characters/arjun.md) `arjun` · Runner · chanakya_motivation
- [Bunty](characters/bunty.md) `bunty` · Student · school_comedy, office_friends
- [Chintu](characters/chintu.md) `chintu` · Kid · school_comedy, family
- [Saaya](characters/chudail.md) `chudail` · Ghost · horror
- [Dadi](characters/dadi.md) `dadi` · Grandmother · horror, family
- [Mummy](characters/mummy.md) `mummy` · Mother · family
- [Narrator](characters/narrator.md) `narrator` · Host · chanakya_motivation
- [Pappu](characters/pappu.md) `pappu` · Student · school_comedy, office_friends
- [Principal](characters/principal.md) `principal` · Principal · school_comedy
- [Riya](characters/riya.md) `riya` · Student · school_comedy, office_friends
- [Sharma Sir](characters/sir.md) `sir` · Teacher · school_comedy
- [Tommy](characters/tommy.md) `tommy` · Dog · horror
- [Chanakya](characters/chanakya.md) `chanakya` · Acharya (teacher) · chanakya_motivation *planned*

## Genres

- `comedy`: default location `classroom`, about 35 s, sfx: boing, boom, click, deflate, ding, heartbeat, phone-ping, pop, ring, sad-trombone, slam, soul-rise, swoosh-up, thud, whoosh
- `drama`: default location `home`, about 45 s, sfx: bell, ding, heartbeat, phone-ping, slam, sting, thud, whoosh
- `horror`: default location `dark-corridor`, about 40 s, sfx: bell, boom, creak, ding, glitch, heartbeat, phone-ping, riser, slam, sting, thud, thunder, whisper, whoosh, wind
- `kids`: default location `home`, about 30 s, sfx: boing, ding, phone-ping, pop, slide-down, sparkle, thud, whoosh
- `motivational`: default location `rooftop-sunrise`, about 30 s, sfx: boom, ding, footsteps, heartbeat, impact, riser, sparkle, thud, whoosh
- `romance`: default location `street`, about 40 s, sfx: ding, heartbeat, phone-ping, pop, sparkle, thud, whoosh
- `thriller`: default location `office`, about 40 s, sfx: boom, ding, glitch, heartbeat, hit, phone-ping, riser, slam, thud, tick, whoosh

## Domains

- `chanakya_motivation` (Chanakya motivation): genre motivational, languages hindi, english
- `family` (Family): genre -, languages hinglish
- `horror` (Horror): genre horror, languages hinglish
- `office_friends` (Office friends): genre comedy, languages hinglish
- `school_comedy` (School comedy): genre comedy, languages hinglish

## Locations

- `abandoned-house`
- `burst`
- `classroom` details: board, chai, clock, fan, poster, teacher-desk, window
- `dark-corridor`
- `forest`
- `gradient`
- `gym`
- `home` details: calendar, clock, photo, plant, sofa, window
- `mountains`
- `night-room`
- `office`
- `phone-bg`
- `plain`
- `rooftop-sunrise`
- `sky`
- `stage`
- `street`
- `temple`
- `track`
- `ashram` (planned G15, drawn as `temple` until then)
- `building_entrance` (planned G9, drawn as `street` until then)
- `chai_tapri` (planned G9, drawn as `street` until then)
- `hospital` (planned G9, drawn as `office` until then)
- `jungle_clearing` (planned G15, drawn as `forest` until then)
- `kids_room` (planned G9, drawn as `home` until then)
- `metro_platform` (planned G9, drawn as `street` until then)
- `park` (planned G9, drawn as `mountains` until then)
- `riverside_ghat` (planned G15, drawn as `temple` until then)
- `temple_courtyard` (planned G9, drawn as `temple` until then)

## Values

- emotions: `idle`, `happy`, `angry`, `scared`, `shocked`, `smug`, `sad`, `cry`, `love`, `determined`, `confused`, `suspicious`, `evil`, `laugh`, `embarrassed`, `secretive`, `dead`, `grin`, `shock`, `thinking`, `shy`
- gestures: `none`, `point`, `point-up`, `hands-up`, `wave`, `facepalm`, `fist`, `shrug`, `thumbs-up`, `phone`, `texting`, `namaste`, `pray`, `clap`, `snatch`, `chin`, `akimbo`, `salute`, `cower`, `belly`, `arms-crossed`, `scratch-head`, `hand-on-neck`, `open-arms`, `hold`
- sizes: `wide`, `full`, `medium`, `close-up`, `ecu`, `insert`, `two-shot`, `ots`, `pov`, `split`
- angles: `eye`, `low`, `high`, `dutch`, `top`
- cameras: `static`, `push-in`, `pull-out`, `pan-left`, `pan-right`, `shake`, `zoom-punch`, `slow-zoom`, `track`
- transitions: `cut`, `whoosh-cut`, `flash`, `fade-black`, `glitch`, `iris`
- held: `phone`, `report-card`, `paper`, `tiffin`, `note`, `key`, `cup`
- chairs: `plastic`, `stool`, `wooden`
- actions: `give`, `handshake`, `hug`, `sit`, `stand`
- positions: `center`, `left`, `right`, `far-left`, `far-right`, `front`, `back`, `back-left`, `back-right`
- styles: `normal`, `whisper`, `loud`
- languages: `hindi`, `hinglish`, `english`
- effects: `dark-overlay`, `tint`, `vignette`, `flash-pulse`, `desaturate`, `grain`, `red-pulse`, `speaker-echo`, `phone-voice`, `reverb`, `robot-voice`
- instruments: `pluck`, `piano`, `pad`, `drone`, `pulse`, `none`
- ambience: `classroom`, `office`, `home`, `street`, `metro`, `train`, `station`, `market`, `forest`, `jungle`, `temple`, `ashram`, `river`, `rain`, `night`, `wind`, `crowd`, `cafe`, `hospital`, `rooftop`
- two-hand gestures (they hide a `held` item; with `held` use a one-hand gesture): `akimbo`, `arms-crossed`, `belly`, `clap`, `cower`, `hands-up`, `namaste`, `open-arms`, `pray`, `shrug`, `snatch`, `texting`
- background_people kind: `generic`, `office`, `students`, `commuters`, `devotees`; pose: `standing`, `seated`, `walking`

## Looks (for new characters)

- kinds: `human`, `animal`, `creature`
- ages: `kid`, `teen`, `young`, `adult`, `old`
- genders: `male`, `female`, `neutral`
- builds: `slim`, `average`, `broad`, `heavy`, `kid`
- face_shapes: `oval`, `round`, `square`, `long`, `heart`, `egg`
- skin_tones: `fair`, `light`, `wheatish`, `honey`, `medium`, `tan`, `dusky`, `brown`, `deep`
- hair: `short`, `spiky`, `puff`, `messy`, `bald`, `bald-sides`, `long`, `bun`, `ponytail`, `braid`, `curly`, `turban`, `hijab`, `side-part`, `buzz`, `none`
- tops: `tshirt`, `shirt-tie`, `shirt`, `kurta`, `saree`, `hoodie`, `blazer`, `uniform`, `dress`, `suit`, `sheet`
- bottoms: `jeans`, `trousers`, `shorts`, `pyjama`, `track`, `skirt`, `saree`, `none`
- shoes: `sneakers`, `formal`, `sandals`, `running`, `school`, `none`
- moustaches: `thin`, `bushy`, `walrus`
- accessories: `glasses`, `round-glasses`, `sunglasses`, `moustache`, `beard`, `bindi`, `earrings`, `nose-ring`, `cap`, `tie`, `necklace`, `dupatta`, `tilak`, `lanyard`, `collar`
- colours: hex `rrggbb` or a name: `red`, `dark-red`, `maroon`, `orange`, `saffron`, `yellow`, `gold`, `mustard`, `green`, `dark-green`, `olive`, `teal`, `cyan`, `sky-blue`, `blue`, `navy`, `purple`, `lavender`, `pink`, `magenta`, `brown`, `tan`, `beige`, `cream`, `white`, `grey`, `light-grey`, `dark-grey`, `charcoal`, `black`

## Location pieces (new locations)

- `arch` (built)
- `bed` (furniture)
- `bench` (furniture) seat
- `board` (built): kind: black/white/notice, text: text60, scribbles: bool
- `building` (built): floors: 1/12, lit: 0/1, style: house/shop/office/haveli/tower
- `bush` (nature): count: 1/12
- `cabinet` (furniture)
- `calendar` (fixtures)
- `ceiling` (built) full width: lights: tube/panel/bulb/none
- `chair` (furniture) seat: style: plastic/wooden/stool/office
- `clock` (fixtures)
- `cloud` (nature): puffs: 2/5
- `cobweb` (horror)
- `cooler` (fixtures)
- `counter` (furniture)
- `crowd` (people): count: 1/20, pose: standing/seated/walking
- `cupboard` (furniture)
- `curtain` (fixtures)
- `debris` (horror)
- `desk` (furniture): monitor: bool
- `display` (built): text: text40, scroll: bool
- `door` (built): style: wood/metal/glass/sliding/gate/curtain, open: 0/1
- `fan` (fixtures): kind: ceiling/table/wall
- `fence` (built): style: wood/bamboo/iron/wire
- `fire` (nature): kind: campfire/yajna_kund/diya/torch, size: 0.5/2
- `floor` (built) full width: surface: tiles/wood/stone/carpet/mud/metal/marble, lines: bool
- `flowers` (nature): count: 1/12
- `frame` (fixtures)
- `grass` (nature): count: 1/12
- `ground` (nature) full width: surface: grass/dirt/sand/stone/mud/road
- `handrail` (fixtures): straps: 0/10
- `hills` (nature) full width: ridges: 1/4
- `hut` (built): style: tile/tin/thatch
- `lamp` (fixtures): kind: street/ceiling/table/lantern/tube/bulb, on: bool
- `map` (built): kind: route/city/world
- `mat` (furniture) seat: kind: dari/chatai/rug
- `monitor` (fixtures): on: bool
- `moon` (nature): phase: full/half/crescent
- `mountains` (nature) full width: ridges: 1/4, snow: bool
- `path` (nature): surface: dirt/stone/brick
- `pillar` (built): style: round/square/carved
- `plant` (fixtures)
- `pole` (fixtures)
- `poster` (built): text: text24, shape: rect/round/arrow
- `printer` (fixtures)
- `railing` (built)
- `rock` (nature) seat: shape: round/flat/boulder
- `roof` (built): style: tile/tin/thatch
- `seat_row` (furniture) seat: count: 2/8, style: metro/bus/waiting
- `shelf` (furniture): items: books/bottles/files/pots
- `shrine` (built)
- `sign` (built): text: text24, shape: rect/round/arrow
- `sky` (nature) full width: time: day/dawn/dusk/night, clouds: 0/6, stars: bool
- `sofa` (furniture) seat
- `stairs` (built): steps: 3/20
- `stall` (built): kind: chai/fruit/paan/snacks/generic, steam: bool
- `sun` (nature): glow: bool
- `table` (furniture): kind: office/dining/card/tea/chowki, cloth: bool
- `tree` (nature): kind: neem/peepal/banyan/palm/pine/mango/bare, sway: bool
- `tulsi` (fixtures)
- `tv` (fixtures): on: bool
- `vehicle` (transport): kind: scooter/bike/car/auto/bus/metro/cycle/cart
- `wall` (built) full width: pattern: plain/tiles/bricks/panels/stone/cracked, skirting: bool
- `water` (nature) full width: kind: river/lake/pond/sea, flow: bool
- `well` (built)
- `window` (built): panes: 1/6, view: sky/city/trees/night/tunnel/none, curtains: none/plain/pattern, bars: bool, broken: bool
- `wires` (fixtures)
- `seat: true` only on pieces marked seat; a line sits there with `seated: true, chair: seat`
- zones: `back-wall`, `floor`, `ceiling`, `left`, `right`, `center`, `far-left`, `far-right`, `foreground-left`, `foreground-right`, `foreground-bottom`; sizes: `small`, `medium`, `large`, `full`
- life: `birds`, `blink`, `clock_tick`, `crowd_bob`, `dust`, `fan_spin`, `fireflies`, `flame`, `flicker`, `leaves`, `passerby`, `rain`, `shake`, `smoke`, `steam`, `students`, `sway`, `water_flow`, `window_scroll`

## Voices (library ids for new characters)

- `abhay_young`: male, young, casual, hinglish
- `abhay_young_polished`: male, young, casual, hinglish
- `akshat_young`: male, young, casual, hinglish
- `anirban_anchor`: male, adult, anchor, hindi
- `anirban_sage`: male, mature, sage, hindi
- `anirban_sage_calm`: male, mature, sage, hindi
- `anirban_sage_en`: male, mature, sage, english
- `anirban_sage_en_calm`: male, mature, sage, english
- `anirban_sage_en_xling`: male, mature, sage, english
- `ishwari_professional`: female, adult, professional, hinglish
- `jahnavi_professional`: female, adult, professional, hinglish
- `malini_narrator`: female, adult, narrator, hindi
- `malini_professional`: female, adult, professional, hinglish
- `nivedita_young`: female, young, casual, hinglish
- `nivedita_young_polished`: female, young, casual, hinglish
- `shaunak_young`: male, young, casual, hinglish
- `siddhant_anchor`: male, adult, anchor, hindi
- `siddhant_anchor_polished`: male, adult, anchor, hindi
- `siddhant_professional`: male, adult, professional, hinglish
- `siddhant_professional_deeper`: male, adult, professional, hinglish
- `sreekar_professional`: male, adult, professional, hinglish
- `svara_pappu_original`: male, young, casual, hinglish
- `svara_sir_original`: male, adult, professional, hinglish
- `tanushree_young`: female, young, casual, hinglish
- `vaidehi_narrator`: female, adult, narrator, hindi
- `vaidehi_narrator_warm`: female, adult, narrator, hindi
- `vasant_sage`: male, mature, sage, hindi
- `vasant_sage_calm`: male, mature, sage, hindi
- `vasant_sage_en`: male, mature, sage, english
- `vrinda_young`: female, young, casual, hinglish

## Planned (accepted now, drawn with a fallback until the stage)

- shot_key `location` (G9) -> background
- shot_key `react` (G7) -> left out
- emotions `calm` (G15) -> idle
- emotions `gentle-smile` (G15) -> happy
- emotions `smile` (G15) -> happy
- emotions `knowing-smirk` (G15) -> smug
- emotions `stern` (G15) -> determined
- emotions `meditative` (G15) -> idle
- poses `standing-scroll` (G15) -> held: paper
- poses `reading-scroll` (G15) -> held: paper
- poses `seated-stone` (G15) -> seated on a stool
- poses `padmasana` (G15) -> seated on a stool, gesture pray
- held `scroll` (G15) -> paper
- held `cards` (G9) -> note
- chairs `seat` (G9) -> stool
- chairs `stone` (G15) -> stool
- gestures `hold-rail` (G9) -> none
- cameras `whip-pan` (G10) -> push-in
- cameras `snap-zoom-out` (G10) -> pull-out
- transitions `match-cut` (G10) -> cut
- transitions `object-wipe` (G10) -> cut
- transitions `smash-cut` (G10) -> cut
- transitions `sound-lead` (G10) -> cut
- hair `shikha` (G15) -> bald
- bottoms `dhoti` (G15) -> pyjama
- tops `angavastram` (G15) -> kurta
- shoes `khadau` (G15) -> sandals
- accessories `tripundra` (G15) -> tilak
- accessories `rudraksha` (G15) -> necklace
- accessories `janeu` (G15) -> left out
- species_animal `cat` (later) -> dog
- species_animal `monkey` (later) -> dog
- species_animal `cow` (later) -> dog
- species_animal `parrot` (later) -> dog
- species_creature `robot` (later) -> ghost
- species_creature `alien` (later) -> ghost
- species_creature `demon` (later) -> ghost
- focus `<piece name>` (G9) -> size wide
- prop_text `text on held items, props and pieces` (G9/G15) -> shown as that shot's caption
- background_people `crowd / passerby` (G9) -> left out
- ambience `*` (G11) -> none
- locations `pack locations (pieces / images)` (G9) -> the location's fallback
- characters `chanakya` (G15) -> inline stand-in look (kurta, pyjama, sandals, bald, tilak)
- reserved_locations `metro_platform` (G9) -> street
- reserved_locations `hospital` (G9) -> office
- reserved_locations `building_entrance` (G9) -> street
- reserved_locations `chai_tapri` (G9) -> street
- reserved_locations `park` (G9) -> mountains
- reserved_locations `kids_room` (G9) -> home
- reserved_locations `temple_courtyard` (G9) -> temple
- reserved_locations `ashram` (G15) -> temple
- reserved_locations `jungle_clearing` (G15) -> forest
- reserved_locations `riverside_ghat` (G15) -> temple
