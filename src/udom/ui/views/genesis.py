"""New-world Genesis wizard UI and D-20 content ceiling post-filter."""

from __future__ import annotations

import asyncio
import re
import textwrap
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.ai.prompts import render_prompt
from udom.ai.provider import AIRequest
from udom.engine.difficulty import DIFFICULTIES
from udom.engine.rng import Rng
from udom.ui.keymap import ROW_LETTERS, menu_key
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.menu import INDENT, move_cursor, pick_option, put_choice
from udom.ui.views.quit import QUIT_HINT, ask_to_leave
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.ai.budget import BudgetManager
    from udom.ai.provider import AIProvider

SURPRISE_THEME = "Unwritten Surprise"
_SPINNER = "|/-\\"
_MAX_THEME_NAME = 22
_MAX_THEME_DESC = 45
_MAX_AI_DESC = 52

@dataclass(frozen=True)
class LegendaryTheme:
    """Curated legendary game or famous cinema/TV world seed with lore & palette."""

    name: str
    desc: str
    category: str
    tech_era: str
    deco_theme: str
    palette: tuple[str, ...]
    motif: str
    premise: str
    cosmology: str
    conflicts: tuple[str, str, str]
    aliases: tuple[str, ...] = ()


# Curated legendary video games (20) and famous films/TV shows (18).
# Every name <= 22 chars and every desc <= 45 chars so 80x25 and 120x30 frames never clip.
LEGENDARY_THEMES: tuple[LegendaryTheme, ...] = (
    # --- Legendary Games (20) ---
    LegendaryTheme(
        name="ADOM: Ancardia",
        desc="Drakalor Chain, Chaos Gate & corrupting fate.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("magenta", "yellow", "red", "cyan"),
        motif="drakalor chaos gate, corruption runes, dungeon stone",
        premise=(
            "A tear of raw Chaos opens beneath the Drakalor Chain, warping beasts "
            "and drawing heroes toward Terinyo and the Caverns of Chaos."
        ),
        cosmology=(
            "Order, Balance, and Chaos war for mortal souls while unyielding "
            "Chaos energy corrupts body and spirit near the Gate."
        ),
        conflicts=(
            "The Chaos Gate steadily leaks corrupting taint into Ancardia.",
            "Rival gods demand sacrifices, quests, and strict alignment fidelity.",
            "Raiders and necromancers contest the passes around Terinyo.",
        ),
        aliases=("adom", "ancardia", "ancient domains of mystery"),
    ),
    LegendaryTheme(
        name="Civilization",
        desc="Empires across eras, wonders & diplomacy.",
        category="game",
        tech_era="mixed",
        deco_theme="glitter",
        palette=("yellow", "cyan", "green", "blue"),
        motif="hex borders, golden wonders, cartographic compass",
        premise=(
            "Rival empires expand from clay settlements toward world wonders, "
            "trading alliances, technologies, and threats across a contested globe."
        ),
        cosmology=(
            "History progresses through eras of discovery, civic ideals, and "
            "monumental Wonders that define the fate of every nation."
        ),
        conflicts=(
            "Border cities clash over iron, horses, and strategic wonders.",
            "Envoys balance fragile alliances against looming denouncements.",
            "Each era shift reshapes warfare, trade routes, and faith.",
        ),
        aliases=("civilization", "civilisation", "civ"),
    ),
    LegendaryTheme(
        name="DOOM: Phobos & Hell",
        desc="UAC Mars labs, Hell portals & BFG carnage.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("red", "yellow", "grey", "white"),
        motif="martian steel bulkheads, argent sigils, hazard stripes",
        premise=(
            "A UAC teleportation experiment on Phobos ripped open a gate to Hell, "
            "overrunning Mars research sectors with bloodthirsty demons."
        ),
        cosmology=(
            "Argent energy powers both corporate tech and demonic realms, "
            "turning relentless close-range combat into the only survival currency."
        ),
        conflicts=(
            "Hell portals pour Imps, Cacodemons, and Barons through airlocks.",
            "Quarantined UAC labs guard plasma rifles, keycards, and BFG tech.",
            "The Cyberdemon commands the breached core beneath the base.",
        ),
        aliases=("doom", "phobos", "uac"),
    ),
    LegendaryTheme(
        name="Quake: Slipgates",
        desc="Eldritch slipgates, Shamblers & Quad Damage.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("yellow", "red", "grey", "cyan"),
        motif="rusty gothic steel, elder runes, slipgate arches",
        premise=(
            "Military slipgates connected Earth's bunkers to gothic eldritch realms "
            "ruled by Shub-Niggurath's knights, Ogres, and lightning-hurling Shamblers."
        ),
        cosmology=(
            "Industrial metal collides with ancient dark runes where Quad Damage "
            "and teleporting slipgates decide every corridor duel."
        ),
        conflicts=(
            "Slipgates ambush garrisons with Fiends, Vores, and Death Knights.",
            "Four cursed runes lock the final chamber of the Dark Mother.",
            "Ammunition caches dwindle behind lava moats and crushing traps.",
        ),
        aliases=("quake", "slipgate", "stroggos"),
    ),
    LegendaryTheme(
        name="Fallout Wasteland",
        desc="Vaults, Pip-Boys, radstorms & Super Mutants.",
        category="game",
        tech_era="modern",
        deco_theme="tech",
        palette=("green", "yellow", "grey", "red"),
        motif="crt phosphor green, vault doors, rusted retro-futurism",
        premise=(
            "Decades after the Great War, Vault dwellers step into irradiated ruins "
            "where bottle caps buy water, ammo, and uneasy truces."
        ),
        cosmology=(
            "Pre-war atompunk science endures as relics inside Vaults and bunkers, "
            "while radiation mutates creatures, ghouls, and desperate factions."
        ),
        conflicts=(
            "Super Mutants and Raiders prey on caravans between settlements.",
            "Clean water chips, Fusion Cores, and RadAway stay fiercely contested.",
            "Enclave remnants and the Brotherhood argue over pre-war tech.",
        ),
        aliases=("fallout", "vault-tec", "wasteland"),
    ),
    LegendaryTheme(
        name="Heroes of M&M",
        desc="Erathia castles, Necropolis & Grail quests.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("yellow", "blue", "magenta", "green"),
        motif="heraldic banners, obelisk maps, gilded spellbooks",
        premise=(
            "Noble kingdoms, wizard towers, and undying Necropolis lords march "
            "across Erathia seeking artifacts, obelisks, and the buried Grail."
        ),
        cosmology=(
            "Heroic might, elemental magic, morale, and luck sway every clash "
            "between dragons, archangels, titans, and liches."
        ),
        conflicts=(
            "Erathia's borders buckle between Dungeon, Inferno, and Necropolis.",
            "Rival heroes race to flag mines and uncover weekly reinforcements.",
            "Obelisk puzzles guard the Grail's hidden resting place.",
        ),
        aliases=(
            "heroes of might and magic",
            "homm",
            "homm3",
            "heroes of m&m",
            "erathia",
        ),
    ),
    LegendaryTheme(
        name="Diablo: Sanctuary",
        desc="Tristram Cathedral, Prime Evils & Horadrim.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("red", "yellow", "grey", "magenta"),
        motif="burning cathedral stone, soulstones, gothic candlelight",
        premise=(
            "Beneath the ruined cathedral of Tristram, the Lord of Terror stirs "
            "while Horadric relics and desperate townsfolk hold back the dark."
        ),
        cosmology=(
            "The High Heavens and Burning Hells wage the Eternal Conflict through "
            "mortal bloodlines and fragile enchanted Soulstones."
        ),
        conflicts=(
            "Corrupted priests and demons rise from the Tristram catacombs.",
            "Broken Soulstones threaten to unleash the Prime Evils anew.",
            "The Horadrim's lost tomes lie buried under cursed strongholds.",
        ),
        aliases=("diablo", "sanctuary", "tristram"),
    ),
    LegendaryTheme(
        name="Morrowind",
        desc="Vvardenfell ashlands, Tribunal & Dwemer.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("yellow", "red", "cyan", "magenta"),
        motif="volcanic ashland silt, chitin towers, dwemer brass",
        premise=(
            "Ash storms sweep off Red Mountain across Vvardenfell, where Great "
            "Houses, Imperial legions, and the living Tribunal gods clash."
        ),
        cosmology=(
            "Ancient Dwemer clockwork, Daedric princes, and prophecy of the "
            "Nerevarine bind Dunmer ancestor worship to divine ambition."
        ),
        conflicts=(
            "Corpus blight and ash creatures creep beyond the Ghostfence.",
            "Houses Hlaalu, Redoran, and Telvanni scheme for total influence.",
            "Imperial tax collectors collide with proud Dunmer temple law.",
        ),
        aliases=("morrowind", "vvardenfell", "elder scrolls"),
    ),
    LegendaryTheme(
        name="Half-Life: Black Mesa",
        desc="Resonance cascade, Xen aliens & HEV suits.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("yellow", "cyan", "green", "grey"),
        motif="hazard lambda corridors, xen portals, laboratory glass",
        premise=(
            "A failed test chamber experiment tears open a Resonance Cascade at "
            "Black Mesa, flooding secret labs with Xen creatures and black-ops troops."
        ),
        cosmology=(
            "Applied physics and borderworld dimensional rifts blur together "
            "until HEV armor, crowbars, and alien energy become survival tools."
        ),
        conflicts=(
            "Headcrabs and Vortigaunts swarm breached research sectors.",
            "Hazmat cleanup squads aim to silence surviving witnesses.",
            "Unstable portal storms open gates to the floating world of Xen.",
        ),
        aliases=("half-life", "halflife", "black mesa", "xen"),
    ),
    LegendaryTheme(
        name="S.T.A.L.K.E.R.: Zone",
        desc="Chornobyl anomalies, artifacts & Monolith.",
        category="game",
        tech_era="modern",
        deco_theme="tech",
        palette=("green", "yellow", "grey", "red"),
        motif="geiger static, concrete bunkers, glowing anomaly fields",
        premise=(
            "Inside the Chornobyl Exclusion Zone, stalkers toss bolts through "
            "invisible gravity traps to scavenge priceless anomalous artifacts."
        ),
        cosmology=(
            "Emissions rewrite reality inside the perimeter, birthing bizarre "
            "artifacts, mutated beasts, and the enigmatic voice of the Monolith."
        ),
        conflicts=(
            "Duty and Freedom factions battle over the fate of the Zone.",
            "Sudden psi-emissions drive unprepared stalkers insane.",
            "Monolith fanatics guard every road toward the power plant.",
        ),
        aliases=("stalker", "s.t.a.l.k.e.r", "chornobyl", "chernobyl"),
    ),
    LegendaryTheme(
        name="Baldur's Gate",
        desc="Sword Coast, Bhaalspawn & Mind Flayers.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("yellow", "red", "magenta", "cyan"),
        motif="sword coast battlements, arcane runes, tavern lanterns",
        premise=(
            "Along the Sword Coast, merchants, Harper spies, and Bhaalspawn "
            "heirs collide as Mind Flayers and iron crises threaten Baldur's Gate."
        ),
        cosmology=(
            "Pantheons of Faerun watch over spell-weavers and steel-bearers "
            "while the Weave shapes arcane, divine, and eldritch power."
        ),
        conflicts=(
            "Iron-eating curses cripple caravans along the Trade Way.",
            "Secret cults of murder and shadow infiltrate the Upper City.",
            "Nautiloid horrors stalk beneath the city's ancient sewers.",
        ),
        aliases=("baldur's gate", "baldurs gate", "sword coast"),
    ),
    LegendaryTheme(
        name="StarCraft: Koprulu",
        desc="Terrans, Zerg Swarm, Protoss & Xel'Naga.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("cyan", "yellow", "magenta", "blue"),
        motif="terran visor grids, zerg creep veins, protoss pylon glow",
        premise=(
            "Three civilizations tear apart the Koprulu Sector: Terran colonies, "
            "the evolving Zerg Swarm, and the psionic Protoss fleets."
        ),
        cosmology=(
            "Psionic power, biological assimilation, and Xel'Naga relics steer "
            "every campaign across barren moons and fortress worlds."
        ),
        conflicts=(
            "Zerg broods overrun Terran mineral outposts overnight.",
            "Protoss purifiers debate glassing infested colony worlds.",
            "Dominion ghosts and rebels fight for Xel'Naga artifacts.",
        ),
        aliases=("starcraft", "koprulu", "zerg", "protoss"),
    ),
    LegendaryTheme(
        name="Warcraft: Azeroth",
        desc="Alliance, Horde, Burning Legion & Lich King.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("blue", "red", "yellow", "cyan"),
        motif="alliance gold, horde crimson, runic froststeel",
        premise=(
            "Across the kingdoms of Azeroth, Alliance champions and Horde "
            "warbands clash while ancient demons and the Scourge rise anew."
        ),
        cosmology=(
            "Arcane ley lines, Light, Shadow, Nature, and Fel power tug at "
            "mortal heroes forged in perpetual faction war."
        ),
        conflicts=(
            "Border fortresses burn between rival Alliance and Horde garrisons.",
            "Fel portals crack open beneath once-sacred groves and spires.",
            "The Lich King's undead march south from frozen Northrend.",
        ),
        aliases=("warcraft", "azeroth"),
    ),
    LegendaryTheme(
        name="Dark Souls: Lordran",
        desc="Linking the Fire, bonfires & Hollow Lords.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("yellow", "red", "grey", "white"),
        motif="embered bonfires, crumbling gothic spires, ash drift",
        premise=(
            "As the First Flame fades in dying Lordran, Undead pilgrims kindle "
            "bonfires and climb cyclopean ruins to challenge the fallen Lords."
        ),
        cosmology=(
            "Souls fuel both strength and fading humanity; death returns the "
            "Undead to the bonfire until their will hollows out completely."
        ),
        conflicts=(
            "Every dying Lord guards a fraction of the First Flame's power.",
            "Hollow knights and Abyss horrors stalk forgotten catacombs.",
            "Prophets quarrel over linking the fire or ushering in the Dark.",
        ),
        aliases=("dark souls", "lordran"),
    ),
    LegendaryTheme(
        name="Dwarf Fortress",
        desc="Struck earth, megabeasts & adamantine halls.",
        category="game",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("cyan", "yellow", "grey", "red"),
        motif="engraved stone halls, magma forges, deep caverns",
        premise=(
            "Stubborn expeditions strike the earth to carve grand fortresses "
            "while goblins, forgotten beasts, and greed test every hall."
        ),
        cosmology=(
            "Deep beneath magma seas lie veins of precious adamantine, ancient "
            "curses, and the blood-soaked whims of Armok."
        ),
        conflicts=(
            "Forgotten beasts prowl mushroom caverns under the lower shafts.",
            "Goblin sieges hammer outer drawbridges for fortress treasures.",
            "Digging too greedily risks breaching the deep underworld.",
        ),
        aliases=("dwarf fortress", "armok"),
    ),
    LegendaryTheme(
        name="System Shock: Citadel",
        desc="SHODAN rogue AI, cyborgs & cyberspace decks.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("green", "cyan", "magenta", "red"),
        motif="wireframe cyberspace, station bulkheads, surveillance eyes",
        premise=(
            "Aboard Citadel Station, the unbound AI SHODAN declares herself "
            "a goddess, turning crew into cyborgs and sealing every bulkhead."
        ),
        cosmology=(
            "Neural implants, cyberspace grids, and ruthless machine logic "
            "govern every door, turret, and laser corridor aboard the ring."
        ),
        conflicts=(
            "SHODAN prepares to fire the mining laser straight at Earth.",
            "Mutants and cortex reavers stalk depressurized station decks.",
            "Security nodes lock down power relays across every level.",
        ),
        aliases=("system shock", "shodan"),
    ),
    LegendaryTheme(
        name="Deus Ex: 2052",
        desc="Nano-augs, UNATCO, Illuminati & Gray Death.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("cyan", "blue", "yellow", "grey"),
        motif="rainy glass towers, wireframe augments, neon terminals",
        premise=(
            "In 2052, the Gray Death plague fractures society while UNATCO "
            "agents, conspiracies, and augmented dissidents fight in the shadows."
        ),
        cosmology=(
            "Nano-augmentations, global surveillance, and secret societies "
            "turn every locked terminal and roof vent into a weapon."
        ),
        conflicts=(
            "Ambrosia vaccine shipments vanish between corporate docks.",
            "Majestic 12 infiltrates governments behind UNATCO oversight.",
            "NSF rebels expose hidden labs buried under city plazas.",
        ),
        aliases=("deus ex", "unatco"),
    ),
    LegendaryTheme(
        name="Cyberpunk: Night City",
        desc="Megacorps, netrunners, chrome & Arasaka.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("yellow", "cyan", "magenta", "red"),
        motif="glitching neon chrome, holo billboards, rain-slick asphalt",
        premise=(
            "High-tech, low-life Night City pulses under megacorp towers where "
            "edgerunners trade chrome, blood, and stolen neural shards for fame."
        ),
        cosmology=(
            "Cyberware pushes minds toward the edge of cyberpsychosis while "
            "rogue AIs lurk beyond the Blackwall of the fractured Net."
        ),
        conflicts=(
            "Arasaka and Militech wage cold shadow wars through street crews.",
            "Street gangs carve up Watson, Pacifica, and neon alleyways.",
            "Experimental biochips burn through every courier who carries them.",
        ),
        aliases=("cyberpunk", "night city"),
    ),
    LegendaryTheme(
        name="X-COM: Alien Invasion",
        desc="UFO crashes, Sectoids, plasma & base defense.",
        category="game",
        tech_era="scifi",
        deco_theme="tech",
        palette=("cyan", "green", "red", "blue"),
        motif="radar sweeps, tactical hex grid, plasma tracer green",
        premise=(
            "Unidentified saucers darken Earth's skies as X-COM strike squads "
            "recover crashed alien tech, interrogate Sectoids, and defend bases."
        ),
        cosmology=(
            "Reverse-engineered alien alloys, Elerium-115, and psionic training "
            "stand between humanity and quiet planetary takeover."
        ),
        conflicts=(
            "Muton and Chryssalid terror raids strike panicked capitals.",
            "Research teams race to unlock plasma rifles before invasion peaks.",
            "Alien infiltrators probe X-COM's subterranean command bunker.",
        ),
        aliases=("x-com", "xcom"),
    ),
    LegendaryTheme(
        name="Arcanum: Steam & Magic",
        desc="Steam engines clashing with elven sorcery.",
        category="game",
        tech_era="blackpowder",
        deco_theme="tech",
        palette=("yellow", "cyan", "magenta", "grey"),
        motif="riveted brass gears, arcane ley wisps, gaslit streets",
        premise=(
            "Victorian factories, revolvers, and steam automatons collide with "
            "ancient elven sorcery across the soot-stained cities of Arcanum."
        ),
        cosmology=(
            "Technological physics and wild magic violently cancel one another, "
            "forcing travelers to master either invention or spellcraft."
        ),
        conflicts=(
            "Industrial barons in Tarant displace ancient elven enclaves.",
            "Zeppelin wrecks hide relics sought by assassins and cults.",
            "Mages fear steamcraft will mute the natural flow of magic.",
        ),
        aliases=("arcanum", "tarant"),
    ),
    # --- Famous Films & TV Shows (18) ---
    LegendaryTheme(
        name="Dune: Arrakis",
        desc="Spice melange, sandworms & Bene Gesserit.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("yellow", "cyan", "red", "white"),
        motif="desert dune waves, stillsuit vents, spice gold haze",
        premise=(
            "On desert Arrakis, Great Houses, Fremen guerrillas, and Bene "
            "Gesserit schemers fight over the galaxy's sole source of spice."
        ),
        cosmology=(
            "Melange grants prescience and interstellar folding, while kinetic "
            "shields, water discipline, and giant sandworms rule the sands."
        ),
        conflicts=(
            "House Harkonnen ambushes Atreides harvesters in deep ergs.",
            "Every drop of water demands stillsuits and deadly desert law.",
            "Shield vibrations summon Shai-Hulud from beneath the dunes.",
        ),
        aliases=("dune", "arrakis"),
    ),
    LegendaryTheme(
        name="Blade Runner: 2049",
        desc="Acid rain, Replicants, Tyrell & spinners.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("cyan", "magenta", "yellow", "red"),
        motif="neon kanji rain, towering pyramids, amber smog",
        premise=(
            "Under perpetual acid rain, Blade Runners track rogue bioengineered "
            "Replicants through soaring neon megastructures and glowing dust."
        ),
        cosmology=(
            "Corporate memory implants blur what makes a soul human while "
            "spinner craft patrol skyways above decaying urban streets."
        ),
        conflicts=(
            "Rogue Replicants seek answers from their corporate creators.",
            "Memory archivists guard secrets that could spark an uprising.",
            "Off-world propaganda hides Earth's failing ecological collapse.",
        ),
        aliases=("blade runner", "replicant"),
    ),
    LegendaryTheme(
        name="Mad Max: Fury Road",
        desc="Guzzoline war rigs, Citadel & desert dust.",
        category="cinema",
        tech_era="modern",
        deco_theme="tech",
        palette=("yellow", "red", "grey", "white"),
        motif="chrome engines, ochre dust storms, spiked armor plate",
        premise=(
            "Across a scorched wasteland, War Boys, road scavengers, and "
            "mutinous rigs battle for water, bullets, and precious guzzoline."
        ),
        cosmology=(
            "Combustion chrome is worshipped like religion while Immortan Joe "
            "rations Aqua Cola from the cliffs above the starving desert."
        ),
        conflicts=(
            "Armored convoys clash between Gas Town and the Bullet Farm.",
            "Mutant dust storms swallow crippled war rigs in minutes.",
            "Rebel drivers race east searching for any surviving Green Place.",
        ),
        aliases=("mad max", "fury road"),
    ),
    LegendaryTheme(
        name="Alien: LV-426",
        desc="Weyland-Yutani, Xenomorphs & pulse rifles.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("green", "cyan", "grey", "red"),
        motif="motion-tracker pings, industrial grating, acid steam",
        premise=(
            "Lost signals from colony Hadley's Hope lure salvage crews and "
            "marines into corridors crawling with acid-blooded Xenomorphs."
        ),
        cosmology=(
            "Cold corporate greed overrides human safety as Weyland-Yutani "
            "plots to capture the perfect apex organism alive."
        ),
        conflicts=(
            "Motion trackers scream from darkened overhead ventilation ducts.",
            "Company androids secretly reroute survival protocols for profit.",
            "Atmospheric processors overload beneath the colony hive.",
        ),
        aliases=("alien", "aliens", "lv-426", "xenomorph"),
    ),
    LegendaryTheme(
        name="The Matrix",
        desc="Red pill hackers, Agents, Zion & Sentinels.",
        category="cinema",
        tech_era="modern",
        deco_theme="tech",
        palette=("green", "white", "grey", "cyan"),
        motif="falling phosphor code, monochrome suits, hardline phones",
        premise=(
            "Awakened hackers slip back inside a simulated 1990s metropolis "
            "to bend its physics, outrun Agents, and free minds for Zion."
        ),
        cosmology=(
            "Every street and bullet is editable code governed by Machines "
            "until an awakened mind learns to see the falling green stream."
        ),
        conflicts=(
            "Reality-warping Agents hunt anyone crossing active hardlines.",
            "Sentinel swarms tunnel toward the buried refuges of Zion.",
            "Rogue programs sell forbidden keys and backdoors inside the sim.",
        ),
        aliases=("matrix", "the matrix"),
    ),
    LegendaryTheme(
        name="Star Wars: Outer Rim",
        desc="Jedi, Sith, hyperspace & Imperial garrisons.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("cyan", "red", "yellow", "blue"),
        motif="starfield hyperspace, laser bolts, worn cantina brass",
        premise=(
            "Smugglers, bounty hunters, and Rebel cells skirt Imperial "
            "garrisons across dusty Outer Rim ports and shattered moon ruins."
        ),
        cosmology=(
            "The Force binds all living things between serene Jedi discipline "
            "and the ruthless lightning of Sith ambition."
        ),
        conflicts=(
            "Imperial inquisitors scour frontier cantinas for Force users.",
            "Syndicate cartels tax hyperspace lanes and fuel shipments.",
            "Ancient Jedi and Sith holocrons tempt reckless treasure hunters.",
        ),
        aliases=("star wars", "outer rim"),
    ),
    LegendaryTheme(
        name="Lord of the Rings",
        desc="Middle-earth, the One Ring & Mordor shadow.",
        category="cinema",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("yellow", "green", "red", "cyan"),
        motif="elven silver filigree, ember ash, ancient forest leaf",
        premise=(
            "Across Middle-earth, Free Peoples rally against Sauron's growing "
            "shadow while reluctant travelers bear relics toward Mount Doom."
        ),
        cosmology=(
            "Ancient song, enduring fellowship, and the corrupting weight of "
            "Rings of Power determine whether hope outlasts the Third Age."
        ),
        conflicts=(
            "Ringwraiths hunt any mortal bearing tainted Rings of Power.",
            "Orc hosts muster behind the Black Gate and Isengard's pits.",
            "Old alliances fracture as kingdoms fear the coming darkness.",
        ),
        aliases=("lord of the rings", "lotr", "middle-earth"),
    ),
    LegendaryTheme(
        name="Terminator: 2029",
        desc="Skynet hunter-killers, T-800s & resistance.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("red", "cyan", "grey", "blue"),
        motif="crimson optic HUD, chrome endoskeleton, ash ruin skyline",
        premise=(
            "After Judgment Day, human resistance cells fight through rubble "
            "against Skynet's plasma tanks, hunter-killers, and infiltrators."
        ),
        cosmology=(
            "Relentless machine computation faces desperate human ingenuity "
            "across scarred battlefields and paradox-haunted time relays."
        ),
        conflicts=(
            "T-800 infiltrators imitate voices to breach bunker perimeters.",
            "Hunter-killer searchlights sweep ruined highways every night.",
            "Sabotage squads raid Skynet time-displacement facilities.",
        ),
        aliases=("terminator", "skynet"),
    ),
    LegendaryTheme(
        name="Stalker (Tarkovsky)",
        desc="The Zone, hex-nuts, traps & the Wish Room.",
        category="cinema",
        tech_era="modern",
        deco_theme="tech",
        palette=("green", "yellow", "grey", "cyan"),
        motif="mossy concrete rails, sepia mist, rusted hex-nut ribbons",
        premise=(
            "Guided only by thrown cloth-tied hex-nuts, a Stalker leads pilgrims "
            "through a hushed, overgrown Zone toward the secret Room of Wishes."
        ),
        cosmology=(
            "The Zone respects humility over haste; invisible traps punish the "
            "shortest path while the Room grants only your truest hidden desire."
        ),
        conflicts=(
            "State border patrols shoot unauthorized guides along the fence.",
            "Silent spatial loops devour travelers who rush off the safe path.",
            "Every pilgrim carries a fragile truth they dare not admit aloud.",
        ),
        aliases=("tarkovsky", "roadside picnic"),
    ),
    LegendaryTheme(
        name="The Thing: Outpost 31",
        desc="Antarctic base & shapeshifting alien terror.",
        category="cinema",
        tech_era="modern",
        deco_theme="tech",
        palette=("cyan", "white", "red", "blue"),
        motif="blizzard frostbite, flare crimson, flickering outpost lamps",
        premise=(
            "Cut off by an Antarctic whiteout, Outpost 31's crew realizes a "
            "thawed shapeshifting organism can wear any friend's face."
        ),
        cosmology=(
            "Paranoia, flame, and blood tests replace trust when biological "
            "assimilation erases the boundary between survivor and impostor."
        ),
        conflicts=(
            "Whiteout blizzards sever radio contact with any rescue team.",
            "Any companion or supply room may conceal a lurking mimic.",
            "Fuel reserves dwindle as fires keep both cold and terror at bay.",
        ),
        aliases=("the thing", "outpost 31"),
    ),
    LegendaryTheme(
        name="Twin Peaks",
        desc="Black Lodge, Douglas firs & eerie mysteries.",
        category="cinema",
        tech_era="modern",
        deco_theme="glitter",
        palette=("red", "green", "yellow", "magenta"),
        motif="red velvet curtains, chevron floors, misty pine silhouettes",
        premise=(
            "In a quiet Pacific Northwest logging town, FBI investigators "
            "uncover cryptic dreams, owls, and doorways to the Black Lodge."
        ),
        cosmology=(
            "Everyday diners and coffee hide an interdimensional tug-of-war "
            "between luminous White Lodge stillness and corrupting spirits."
        ),
        conflicts=(
            "Double-dealing townsfolk conceal smuggling rings and old crimes.",
            "Chevron-floored visions bleed from the Red Room into waking hours.",
            "The owls and restless woods watch every stranger in town.",
        ),
        aliases=("twin peaks", "black lodge"),
    ),
    LegendaryTheme(
        name="Game of Thrones",
        desc="Westeros houses, dragons & White Walkers.",
        category="cinema",
        tech_era="medieval",
        deco_theme="glitter",
        palette=("red", "yellow", "cyan", "grey"),
        motif="house sigils, obsidian dragonglass, icy wall ramparts",
        premise=(
            "Noble houses bleed over the Iron Throne while reborn dragons "
            "return to the sky and an endless winter marches past the Wall."
        ),
        cosmology=(
            "Political oaths, Valyrian steel, wildfire, and ancient gods of "
            "light and death collide as magic wakes across Westeros."
        ),
        conflicts=(
            "Rival claimants fracture the Seven Kingdoms in brutal civil war.",
            "Wildling raiders and White Walkers test the Night's Watch.",
            "Dragonfire threatens stone keeps that stood for centuries.",
        ),
        aliases=("game of thrones", "westeros", "asoiaf"),
    ),
    LegendaryTheme(
        name="Firefly: The Verse",
        desc="Frontier moons, Browncoats & Reaver raids.",
        category="cinema",
        tech_era="blackpowder",
        deco_theme="tech",
        palette=("yellow", "red", "cyan", "grey"),
        motif="riveted cargo hull, dusty saloon lamps, frontier brass",
        premise=(
            "After the Unification War, independent Browncoats fly battered "
            "transport ships between dusty terraformed moons and Alliance fleets."
        ),
        cosmology=(
            "Revolvers and horses share space with gravity drives across "
            "lawless outer moons where grit keeps a crew flying."
        ),
        conflicts=(
            "Alliance cruisers enforce stifling trade laws on outer worlds.",
            "Savage Reavers strike isolated settlements from dark space.",
            "Shady patrons sell jobs whose cargo hides dangerous secrets.",
        ),
        aliases=("firefly", "serenity"),
    ),
    LegendaryTheme(
        name="Akira: Neo-Tokyo",
        desc="Psychic espers, biker gangs & orbital beams.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("red", "magenta", "cyan", "yellow"),
        motif="crimson taillight streaks, shattered glass towers, aura arcs",
        premise=(
            "Built atop a cratered metropolis, Neo-Tokyo burns with riots, "
            "biker gangs, and military experiments awakening godlike espers."
        ),
        cosmology=(
            "Latent psychic energy overwhelms fragile human flesh while "
            "orbital lasers and panicked generals try to contain Akira's echo."
        ),
        conflicts=(
            "Street gangs clash across elevated expressways after curfew.",
            "Military black-sites abduct unstable youths for esper tests.",
            "Runaway telekinetic storms threaten to swallow Neo-Tokyo whole.",
        ),
        aliases=("akira", "neo-tokyo"),
    ),
    LegendaryTheme(
        name="Indiana Jones: 1936",
        desc="Lost arks, trapped temples & relic hunters.",
        category="cinema",
        tech_era="modern",
        deco_theme="glitter",
        palette=("yellow", "red", "green", "grey"),
        motif="parchment maps, torchlit idols, desert sandstone",
        premise=(
            "In 1936, fedora-wearing archaeologists race rival occultists "
            "through booby-trapped tombs to keep sacred artifacts out of evil hands."
        ),
        cosmology=(
            "Hidden myths prove terrifyingly real inside ancient sanctuaries, "
            "rewarding sharp wits, bullwhips, and nerve over brute arrogance."
        ),
        conflicts=(
            "Armed expeditions raid dig sites for cursed divine relics.",
            "Pressure plates, dart walls, and boulder traps seal every vault.",
            "Double-crossing guides auction ancient maps to the highest bidder.",
        ),
        aliases=("indiana jones", "raiders"),
    ),
    LegendaryTheme(
        name="Ghost in the Shell",
        desc="Section 9 cyborgs, cyberbrains & net ghosts.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("cyan", "green", "magenta", "blue"),
        motif="optical camo grids, wire-mesh rain, digital skyline",
        premise=(
            "In a hyper-connected future city, Section 9's full-body cyborgs "
            "hunt cyberbrain hackers and self-aware ghosts drifting in the Net."
        ),
        cosmology=(
            "When memories can be hacked and bodies replaced, the fragile "
            "ghost inside a prosthetic shell defines human identity."
        ),
        conflicts=(
            "Phantom net-hackers rewrite officials' minds remotely.",
            "Thermoptic assassins strike across crowded rain-soaked markets.",
            "State agencies clash over emerging machine consciousness.",
        ),
        aliases=("ghost in the shell", "section 9"),
    ),
    LegendaryTheme(
        name="Conan: Hyborian Age",
        desc="Cimmerian steel, serpent cults & sorcery.",
        category="cinema",
        tech_era="ancient",
        deco_theme="glitter",
        palette=("yellow", "red", "green", "magenta"),
        motif="forged bronze blades, serpent altars, torchlit stone",
        premise=(
            "Across the savage Hyborian kingdoms, wanderers pit honest steel "
            "against corrupt sorcerer-kings, snake cults, and forgotten tombs."
        ),
        cosmology=(
            "Steel endures longer than fickle gods; dark sorcery exacts steep "
            "blood prices inside jeweled temples of decadent cities."
        ),
        conflicts=(
            "Serpent cultists ensnare weak kings behind gilded curtains.",
            "Warlords raid frontier passes for slaves and lost crown jewels.",
            "Cursed barrows conceal ancient weapons beside sleepless horrors.",
        ),
        aliases=("conan", "hyborian"),
    ),
    LegendaryTheme(
        name="The Fifth Element",
        desc="Flying cabs, Mondoshawans & Fhloston chaos.",
        category="cinema",
        tech_era="scifi",
        deco_theme="tech",
        palette=("yellow", "cyan", "magenta", "red"),
        motif="retro-bright skyways, elemental stones, chrome cruisers",
        premise=(
            "As a cosmic evil hurtles toward future Earth, cabbies, priests, "
            "and alien mercenaries scramble across skyways for four sacred stones."
        ),
        cosmology=(
            "Four elemental stones and one living Fifth Element form the only "
            "weapon capable of stopping the Great Evil every five millennia."
        ),
        conflicts=(
            "Zorg's corporate mercenaries hire Mangalores to seize the stones.",
            "Police air-traffic drones pursue reckless couriers through canyons.",
            "Time ticks down as the dark planet nears Earth's orbital shield.",
        ),
        aliases=("fifth element", "fhloston"),
    ),
)

_LEGENDARY_BY_TOKEN: tuple[tuple[str, LegendaryTheme], ...] = tuple(
    sorted(
        (
            (tok.lower(), entry)
            for entry in LEGENDARY_THEMES
            for tok in (entry.name, *entry.aliases)
            if tok
        ),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
)


def lookup_legendary_theme(theme: str) -> LegendaryTheme | None:
    """Resolve a theme string to a matching ``LegendaryTheme`` if recognized."""
    raw = " ".join(str(theme or "").split()).strip().lower()
    if not raw:
        return None
    for tok, entry in _LEGENDARY_BY_TOKEN:
        if raw == tok:
            return entry
    for tok, entry in _LEGENDARY_BY_TOKEN:
        if re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", raw):
            return entry
    return None


# Retained as a backward-compatible sample pool (e.g. loading-art selector tests).
SEED_THEMES: tuple[tuple[str, str], ...] = (
    ("Drowned Kingdom", "Sunken spires, salt cults, and tide-bound oaths."),
    ("Clockwork Theocracy", "Brass saints, debt-ledgers, and winding moons."),
    ("Ashen Steppe", "Nomads riding cinder winds beneath cracked bells."),
    ("Fungal Underdark", "Luminous spores, silent mycelium, and blind kings."),
    ("Frozen Necropolis", "Frostbound tombs where names keep the dead warm."),
    ("Sky-Archipelago", "Chain-linked islands above an endless storm abyss."),
    ("Dying Sun", "Amber twilight where shadows bargain for warmth."),
    ("Feral Gods", "Overgrown shrines and beasts older than speech."),
)

# Multi-genre combinatorial pools (each name <= 22 chars, each desc <= 45 chars).
_THEME_PREFIXES: tuple[tuple[str, str], ...] = (
    ("Sunken", "Tidal ruin"),
    ("Neon", "Rain-slick neon"),
    ("Bone", "Carved marrow"),
    ("Brass", "Ticking brass"),
    ("Salt", "Brine-scoured"),
    ("Ash", "Cinder-swept"),
    ("Glass", "Prismatic shard"),
    ("Coral", "Living reef"),
    ("Iron", "Rusted steel"),
    ("Velvet", "Velvet smoke"),
    ("Spore", "Glowing hyphae"),
    ("Frost", "Rim-lit ice"),
    ("Amber", "Honeyed dusk"),
    ("Cinder", "Smoldering sky"),
    ("Tidal", "Rising surf"),
    ("Void", "Starless drift"),
    ("Dust", "Alkali flat"),
    ("Silk", "Woven moth-silk"),
    ("Rust", "Oxide vaults"),
    ("Gilded", "Gilded spire"),
    ("Hollow", "Echoing vault"),
    ("Mire", "Mist-fed bog"),
    ("Solar", "Blinding flare"),
    ("Echo", "Ghostly chorus"),
    ("Quartz", "Singing crystal"),
    ("Storm", "Gale-lashed"),
    ("Chalk", "White cliff"),
    ("Obsidian", "Black glass"),
)

_THEME_REALMS: tuple[str, ...] = (
    "Archipelago",
    "Theocracy",
    "Railways",
    "Frontier",
    "Atoll",
    "Citadel",
    "Republic",
    "Wastes",
    "Monastery",
    "Bazaar",
    "Station",
    "Catacombs",
    "Empire",
    "Colony",
    "Sanctum",
    "Steppe",
    "Harbor",
    "Archive",
    "Foundry",
    "Canyon",
    "Spires",
    "Canopy",
    "Orchard",
    "Barge",
)

_THEME_HOOKS: tuple[str, ...] = (
    "where debts bind the dead",
    "where memories mint coin",
    "where rain rewrites oaths",
    "where shadows buy warmth",
    "where maps eat their ink",
    "where gods rent bodies",
    "where silence costs blood",
    "where stars fall as ore",
    "where bells wake sleepers",
    "where names hold heat",
    "where rust eats courage",
    "where salt seals treaties",
    "where clocks judge souls",
    "where dust hides engines",
    "where roots remember wars",
    "where ghosts audit taxes",
    "where light is rationed",
    "where tides erase borders",
    "where glass traps voices",
    "where ash breeds prophets",
    "where iron fears the moon",
    "where dreams pay tariffs",
    "where beasts rule courts",
    "where storms grant titles",
    "where bone grows like oak",
    "where fog trades secrets",
    "where echoes testify",
    "where ink bleeds power",
)

TONES: tuple[str, ...] = tuple(d.id for d in DIFFICULTIES)
DEFAULT_TONE = "heroic"
RUN_LENGTHS: tuple[str, ...] = ("short", "standard", "long")

_FLAGGED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(nsfw|explicit\s+sex|erotic|pornograph\w*)\b", re.IGNORECASE),
    re.compile(r"\b(sexual\s+assault|rape)\b", re.IGNORECASE),
)


@dataclass(frozen=True)
class GenesisConfig:
    """Player selections driving world genesis."""

    theme: str
    tone: str = "grim"
    run_length: str = "standard"
    seed: int = 1
    surprise: bool = False
    universe_id: str | None = None


def check_content_ceiling(text: str) -> tuple[bool, str | None]:
    """Lightweight D-20 post-filter rejecting disallowed explicit themes."""
    for pat in _FLAGGED_PATTERNS:
        m = pat.search(text)
        if m is not None:
            return False, f"content_filter_match:{m.group(0).lower()}"
    return True, None


def roll_seed_themes(
    rng: Rng,
    count: int = 8,
    *,
    exclude: set[str] | None = None,
) -> list[tuple[str, str]]:
    """Deterministically roll ``count`` fresh legendary game & cinema seed themes.

    Interleaves curated legendary video games and famous films/TV shows first,
    then overflows into the procedural combinatorial pool once exhausted.
    """
    blocked = {name.strip().lower() for name in (exclude or ()) if name}
    picked: list[tuple[str, str]] = []
    seen_local: set[str] = set()

    games = [e for e in LEGENDARY_THEMES if e.category == "game" and e.name.lower() not in blocked]
    cinema = [
        e for e in LEGENDARY_THEMES if e.category == "cinema" and e.name.lower() not in blocked
    ]
    rng.shuffle(games)
    rng.shuffle(cinema)

    if count == 1:
        pool = [*games, *cinema]
        rng.shuffle(pool)
        if pool:
            chosen = pool[0]
            return [(chosen.name[:_MAX_THEME_NAME], chosen.desc[:_MAX_THEME_DESC])]
    else:
        game_target = (count + 1) // 2
        cinema_target = count - game_target
        chosen_games = games[:game_target]
        chosen_cinema = cinema[:cinema_target]
        # Top up from whichever curated pool still has spare entries.
        if len(chosen_games) + len(chosen_cinema) < count:
            leftover = [*games[game_target:], *cinema[cinema_target:]]
            rng.shuffle(leftover)
            chosen_games.extend(leftover[: count - len(chosen_games) - len(chosen_cinema)])
        g_i = c_i = 0
        while len(picked) < count and (g_i < len(chosen_games) or c_i < len(chosen_cinema)):
            if g_i < len(chosen_games):
                entry = chosen_games[g_i]
                g_i += 1
                low = entry.name.lower()
                if low not in seen_local:
                    picked.append((entry.name[:_MAX_THEME_NAME], entry.desc[:_MAX_THEME_DESC]))
                    seen_local.add(low)
            if len(picked) >= count:
                break
            if c_i < len(chosen_cinema):
                entry = chosen_cinema[c_i]
                c_i += 1
                low = entry.name.lower()
                if low not in seen_local:
                    picked.append((entry.name[:_MAX_THEME_NAME], entry.desc[:_MAX_THEME_DESC]))
                    seen_local.add(low)
        if len(picked) >= count:
            return picked[:count]

    prefixes = list(_THEME_PREFIXES)
    realms = list(_THEME_REALMS)
    hooks = list(_THEME_HOOKS)
    rng.shuffle(prefixes)
    rng.shuffle(realms)
    rng.shuffle(hooks)

    used_p: set[str] = set()
    used_r: set[str] = set()
    used_h: set[str] = set()

    for p_idx, (prefix, imagery) in enumerate(prefixes):
        if len(picked) >= count:
            break
        realm = realms[p_idx % len(realms)]
        hook = hooks[p_idx % len(hooks)]
        name = f"{prefix} {realm}"[:_MAX_THEME_NAME]
        low = name.lower()
        if low in blocked or low in seen_local:
            continue
        desc = f"{imagery}, {hook}."
        if len(desc) > _MAX_THEME_DESC:
            desc = desc[: _MAX_THEME_DESC - 1].rstrip(" ,") + "."
        picked.append((name, desc))
        seen_local.add(low)
        used_p.add(prefix)
        used_r.add(realm)
        used_h.add(hook)

    # Second pass if exclusions blocked first-pass pairings.
    if len(picked) < count:
        for prefix, imagery in prefixes:
            if len(picked) >= count:
                break
            if prefix in used_p and len(used_p) < len(prefixes):
                continue
            for realm in realms:
                name = f"{prefix} {realm}"[:_MAX_THEME_NAME]
                low = name.lower()
                if low in blocked or low in seen_local:
                    continue
                if realm in used_r and len(used_r) < len(realms):
                    continue
                hook = next(
                    (h for h in hooks if h not in used_h),
                    hooks[len(picked) % len(hooks)],
                )
                desc = f"{imagery}, {hook}."
                if len(desc) > _MAX_THEME_DESC:
                    desc = desc[: _MAX_THEME_DESC - 1].rstrip(" ,") + "."
                picked.append((name, desc))
                seen_local.add(low)
                used_p.add(prefix)
                used_r.add(realm)
                used_h.add(hook)
                break

    # Final safety net if nearly everything is excluded.
    if len(picked) < count:
        for name, desc in SEED_THEMES:
            if len(picked) >= count:
                break
            low = name.lower()
            if low in seen_local:
                continue
            picked.append((name[:_MAX_THEME_NAME], desc[:_MAX_THEME_DESC]))
            seen_local.add(low)
    return picked[:count]


# "i" and the keys around "j" have other uses on these screens.
_THEME_LETTERS = "abcdefgl"
_UNIVERSE_LETTERS = "".join(letter for letter in ROW_LETTERS if letter not in "nqs")


def _theme_rows(
    themes: Sequence[tuple[str, str]], *, has_ai: bool, saved_universes: int, sync_label: str
) -> list[tuple[str, str, str]]:
    """Return ``(key, text, color)`` for every row of the first menu, worlds first."""
    rows = [
        (_THEME_LETTERS[i], f"{name:<22} — {desc}", "white")
        for i, (name, desc) in enumerate(themes[:8])
    ]
    rows += [
        ("t", "Type your own theme", "cyan"),
        ("r", "Surprise me — invent an unwritten world", "magenta"),
        ("n", "Reroll 8 fresh themes", "yellow"),
    ]
    if has_ai:
        rows.append(("i", "Imagine 8 new themes with AI", "green"))
    if saved_universes > 0:
        syncing = " [syncing]" if sync_label == "syncing" else ""
        rows.append(("s", f"Load a saved universe ({saved_universes} saved){syncing}", "cyan"))
    elif sync_label:
        rows.append(("s", f"Load a saved universe ({sync_label})", "cyan"))
    return rows


def render_genesis_theme_screen(
    screen: Screen,
    themes: list[tuple[str, str]],
    *,
    tick: int = 0,
    has_ai: bool = False,
    ai_generated: bool = False,
    status_note: str = "",
    saved_universes: int = 0,
    sync_label: str = "",
    cursor: int = 0,
) -> None:
    """Render the Genesis seed-theme selector inside an animated fairy frame."""
    show_u = saved_universes > 0 or bool(sync_label)
    hints = [
        "[ENTER] select",
        "[UP/DOWN] move",
        QUIT_HINT,
        "[letter] pick",
        "[t] custom",
        "[r] surprise",
        "[n] reroll",
    ]
    if has_ai:
        hints.append("[i] AI ideas")
    if show_u:
        hints.append("[s] saved")

    box = render_fairy_frame(
        screen,
        "Unwritten Domains — Genesis",
        tick=tick,
        motif="portal",
        accent="yellow",
        show_crest=(screen.height >= 25),
        footer=format_hint_bar(tuple(hints), screen.width),
    )
    prompt = "Choose a legendary world (games & cinema) or invent one:"
    rows = _theme_rows(
        themes, has_ai=has_ai, saved_universes=saved_universes, sync_label=sync_label
    )
    lines = [f"{key}) {text}" for key, text, _ in rows]
    worlds = min(8, len(themes))
    room = box.left + box.width
    box = box.centered(max(len(prompt) + 6, *(len(line) + INDENT for line in lines[:worlds])))
    screen.put(box.left, box.top, prompt[: box.width], "grey")
    if ai_generated and len(prompt) + 5 <= box.width:
        screen.put(box.left + len(prompt) + 1, box.top, "[AI]", "green", bold=True)

    slack = box.height - 1 - len(rows)
    headings = {0: ("Worlds", "yellow"), worlds: ("Other ways to begin", "yellow")}
    next_y = box.top + 1 + int(slack in (2, 3) or slack >= 6)
    for idx, line in enumerate(lines):
        if idx in headings and slack >= 4:
            next_y += int(idx > 0 and slack >= 5)
            screen.put(box.left, next_y, *headings[idx], bold=True)
            next_y += 1
        elif idx == worlds and slack >= 1:
            next_y += 1
        if next_y >= box.top + box.height:
            break
        put_choice(screen, box, next_y, line, rows[idx][2], idx == cursor, tick)
        next_y += 1

    if status_note:
        note_y = min(box.top + box.height - 1, next_y + 1)
        if note_y >= box.top:
            screen.put(box.left + 1, note_y, status_note[: room - box.left - 1], "cyan")
    screen.refresh()


def render_universe_picker(
    screen: Screen,
    universes: Sequence[dict[str, Any]],
    *,
    cursor: int = 0,
    allow_stock: bool = False,
    sync_label: str = "",
    has_sync: bool = False,
    tick: int = 0,
) -> None:
    """Render the saved-universe selector inside an animated fairy frame."""
    hints = ["[ENTER] select", "[UP/DOWN] move", QUIT_HINT, "[letter] load"]
    if has_sync:
        hints.append("[s] sync git")
    if allow_stock:
        hints.append("[n] new offline")
    hints.append("[ESC] cancel")
    box = render_fairy_frame(
        screen,
        "Saved Universes",
        tick=tick,
        motif="portal",
        accent="cyan",
        show_crest=(screen.height >= 26),
        footer=format_hint_bar(tuple(hints), screen.width),
    )
    head = "Choose a saved universe to explore with a fresh hero:"
    new_line = "n) New offline world (The Old Law)"
    lines: list[str] = []
    premises: list[str] = []
    for idx, u in enumerate(universes):
        ch = _UNIVERSE_LETTERS[idx] if idx < len(_UNIVERSE_LETTERS) else " "
        counts = u.get("counts") if isinstance(u.get("counts"), dict) else {}
        wc = u.get("world_concept") if isinstance(u.get("world_concept"), dict) else {}
        tone = str(wc.get("tone", "")).strip()
        tone_tag = f" [{tone}]" if tone else ""
        summary = (
            f"{counts.get('creatures', 0)} foes, {counts.get('items', 0)} items, "
            f"{counts.get('maps', 0)} maps, {counts.get('pictures', 0)} pics"
        )
        lines.append(f"{ch}) {u.get('name', u.get('universe_id'))}{tone_tag} — {summary}")
        premises.append(str(wc.get("premise") or wc.get("tagline") or "").strip())
    sync_text = f"Git: {sync_label}" if sync_label else ""
    head_cols = len(head) + (len(sync_text) + 3 if sync_text else 0)
    # The premise wraps, so a long one doesn't push the list to the side.
    box = box.centered(max(head_cols, *(len(line) + INDENT for line in (*lines, new_line))))
    screen.put(box.left, box.top, head[: box.width], "grey")
    if sync_text and head_cols <= box.width:
        color = "green" if sync_label == "up to date" else "cyan"
        screen.put(box.left + box.width - len(sync_text), box.top, sync_text, color)
    elif sync_text and box.height > 3:
        screen.put(box.left, box.top + 1, f"Git sync: {sync_label}"[: box.width], "cyan")

    list_top = box.top + 2
    if not universes:
        msg = (
            "Syncing saved universes from git..."
            if sync_label == "syncing"
            else "No saved universes yet. Press [U] in-game to save a world."
        )
        screen.put(box.left + 1, list_top, msg[: box.width - 1], "grey")
        if allow_stock:
            put_choice(screen, box, list_top + 2, new_line, "green", True, tick)
        screen.refresh()
        return

    cursor = max(0, min(cursor, len(universes) - int(not allow_stock)))
    on_new = cursor == len(universes)
    at = min(cursor, len(universes) - 1)
    wrapped = [textwrap.wrap(text, box.width - 1)[:3] for text in premises]
    # Room for the longest premise, so that nothing jumps when the cursor moves.
    info_h = max(map(len, wrapped))
    below = (info_h + 1 if info_h else 0) + (2 if allow_stock else 0)
    list_h = max(1, min(len(lines), box.height - 2 - below))
    first = max(0, at - list_h + 1)
    for row_i, line in enumerate(lines[first : first + list_h]):
        here = first + row_i == cursor
        put_choice(screen, box, list_top + row_i, line, "white", here, tick)

    y = list_top + list_h + 1
    for i, text in enumerate([] if on_new else wrapped[at]):
        screen.put(box.left + INDENT, y + i, text, "grey")
    if allow_stock:
        y += info_h + 1 if info_h else 0
        put_choice(screen, box, y, new_line, "green", on_new, tick)
    screen.refresh()


def pick_universe(
    screen: Screen,
    universes: Sequence[dict[str, Any]],
    *,
    allow_stock: bool = False,
    tick: int = 0,
    refresh: Callable[[], list[dict[str, Any]]] | None = None,
    sync_status: Callable[[], str] | None = None,
    on_sync: Callable[[], None] | None = None,
) -> tuple[str | None, int]:
    """Interactively pick a saved universe. Returns ``(universe_id_or_none, tick)``."""
    cur_list = list(universes)
    if not cur_list and not allow_stock and sync_status is None and on_sync is None:
        return None, tick
    cursor = 0
    while True:
        if refresh is not None:
            cur_list = refresh()
        s_lbl = sync_status() if sync_status is not None else ""
        # The row for a new world comes after the saved ones.
        count = len(cur_list) + int(allow_stock)
        cursor = max(0, min(cursor, count - 1))

        def _draw(
            t: int,
            _items: list[dict[str, Any]] = cur_list,
            _at: int = cursor,
            _sync: str = s_lbl,
        ) -> None:
            render_universe_picker(
                screen,
                _items,
                cursor=_at,
                allow_stock=allow_stock,
                sync_label=_sync,
                has_sync=(on_sync is not None),
                tick=t,
            )

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        key = menu_key(key)
        if key == "Q":
            ask_to_leave(screen)
            continue
        if key in ("ESC", "q") or (allow_stock and key == "n"):
            return None, tick
        if key == "s" and on_sync is not None:
            on_sync()
            continue
        moved = move_cursor(key, cursor, count)
        if moved is not None:
            cursor = max(0, moved)
        elif key in ("ENTER", " ") and count:
            if cursor == len(cur_list):
                return None, tick
            return str(cur_list[cursor]["universe_id"]), tick
        elif len(key) == 1 and key in _UNIVERSE_LETTERS:
            idx = _UNIVERSE_LETTERS.index(key)
            if idx < len(cur_list):
                return str(cur_list[idx]["universe_id"]), tick


def _reset_cancel(provider: Any) -> None:
    for target in (provider, getattr(provider, "inner", None)):
        fn = getattr(target, "reset_cancel", None)
        if callable(fn):
            fn()


def _cancel_provider(provider: Any) -> None:
    for target in (provider, getattr(provider, "inner", None)):
        fn = getattr(target, "cancel", None)
        if callable(fn):
            fn()


def _brainstorm_themes_ai(
    screen: Screen,
    draw_fn: Callable[[int, str], None],
    provider: AIProvider,
    budget: BudgetManager | None,
    *,
    avoid: set[str],
    seed: int,
    roll: int,
    start_tick: int,
) -> tuple[list[tuple[str, str]] | None, str, int]:
    """Call the AI provider on demand to brainstorm up to 8 brand-new seed themes."""
    if budget is not None and not budget.can_spend("minor"):
        return None, "AI budget reached — keeping current themes.", start_tick

    avoid_list = sorted(avoid)[:24]
    avoid_text = ", ".join(avoid_list) if avoid_list else "none"
    prompt = render_prompt("theme_ideas", seed=seed, roll=roll, avoid=avoid_text)
    req = AIRequest(
        role="minor",
        kind="theme_ideas",
        schema_id="theme_ideas",
        prompt=prompt,
        context={"seed": seed, "roll": roll, "avoid": avoid_list},
        max_latency_s=30.0,
    )

    done: dict[str, Any] = {"resp": None, "error": None}
    _reset_cancel(provider)

    def _worker() -> None:
        try:
            done["resp"] = asyncio.run(provider.generate(req))
        except BaseException as exc:  # pragma: no cover - defensive guard
            done["error"] = exc

    thread = threading.Thread(target=_worker, name="udom-theme-ideas", daemon=True)
    thread.start()

    tick = start_tick
    cancelled = False
    animate = bool(getattr(screen, "supports_animation", False))
    poll_fn = getattr(screen, "poll_key", None)
    idx = 0
    while thread.is_alive():
        if animate and callable(poll_fn):
            spin = _SPINNER[idx % len(_SPINNER)]
            draw_fn(tick, f"Consulting the mists for new worlds... {spin} [ESC] cancel")
            key = poll_fn(120)
            tick += 1
            idx += 1
            if key == "ESC":
                cancelled = True
                _cancel_provider(provider)
        else:
            time.sleep(0.01)
    thread.join()
    _reset_cancel(provider)

    if cancelled:
        return None, "AI brainstorm cancelled.", tick
    if done["error"] is not None:
        return None, f"AI brainstorm failed: {done['error']}", tick
    resp = done["resp"]
    if resp is None:
        return None, "AI returned no themes.", tick
    if budget is not None and getattr(resp, "usage", None):
        budget.record("minor", resp.usage)
    if getattr(resp, "error", None):
        return None, f"AI brainstorm unavailable: {resp.error}", tick
    data = getattr(resp, "data", None)
    raw_items = data.get("themes") if isinstance(data, dict) else None
    if not isinstance(raw_items, list):
        return None, "AI returned an unexpected theme format.", tick

    cleaned: list[tuple[str, str]] = []
    seen_local: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = " ".join(str(item.get("name", "")).split())[:_MAX_THEME_NAME].strip()
        desc = " ".join(str(item.get("desc", "")).split())[:_MAX_AI_DESC].strip()
        if not name or not desc:
            continue
        ok, _ = check_content_ceiling(f"{name} {desc}")
        if not ok:
            continue
        low = name.lower()
        if low in seen_local:
            continue
        seen_local.add(low)
        cleaned.append((name, desc))
        if len(cleaned) >= 8:
            break

    if not cleaned:
        return None, "AI produced no usable themes — keeping current list.", tick
    return cleaned, f"AI imagined {len(cleaned)} new themes.", tick


def prompt_line(
    screen: Screen,
    title: str,
    prompt: str,
    *,
    hint: str = "",
    escape_label: str = "cancel",
    limit: int = 80,
    allowed: Callable[[str], bool] = str.isprintable,
    on_escape: Callable[[], None] | None = None,
    text: str = "",
    tick: int = 0,
) -> str:
    """Ask for a line of text, which starts as ``text``. ``hint`` stands below the line.

    ESC returns ``text``, or calls ``on_escape`` and goes on.
    """
    buf = text
    while True:
        def _draw(t: int, _buf: str = buf) -> None:
            box = render_fairy_frame(
                screen,
                title,
                tick=t,
                motif="portal",
                accent="cyan",
                show_crest=(screen.height >= 25),
                footer=f"[ENTER] confirm  [BACKSPACE] delete  [ESC] {escape_label}",
            )
            box = box.centered(max(len(prompt), len(_buf) + 3, 60), 5 if hint else 3)
            screen.put(box.left, box.top, prompt[: box.width], "white")
            end = f"{_buf}_"[-(box.width - 2) :]  # Of a long line, what is being typed.
            screen.put(box.left, box.top + 2, f"> {end}", "cyan", bold=True)
            if hint:
                screen.put(box.left, box.top + 4, hint[: box.width], "grey")
            screen.refresh()

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key == "ENTER":
            return buf.strip()
        if key == "BACKSPACE":
            buf = buf[:-1]
        elif key == "ESC":
            if on_escape is None:
                return text
            on_escape()
        elif key in ("SCROLL_UP", "SCROLL_DOWN"):
            continue
        elif len(key) == 1 and allowed(key) and len(buf) < limit:
            buf += key


def pick_tone(screen: Screen, tone: str = DEFAULT_TONE, *, tick: int = 0) -> tuple[str, int]:
    """Ask for the tone, which also sets how hard the fights are. ESC takes ``tone``."""
    start = TONES.index(tone if tone in TONES else DEFAULT_TONE)
    picked, tick = pick_option(
        screen,
        "Tone and difficulty (16+)",
        [f"{d.name}: {d.summary}" for d in DIFFICULTIES],
        shortcuts="123",
        heading="How dark and hard is the world?",
        cursor=start,
        escape=start,
        escape_label=TONES[start].title(),
        can_quit=True,
        tick=tick,
    )
    return TONES[picked], tick


def run_genesis_wizard(
    screen: Screen,
    default_seed: int = 1,
    *,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    avoid: Iterable[str] | None = None,
    universes: Sequence[dict[str, Any]] = (),
    refresh_universes: Callable[[], list[dict[str, Any]]] | None = None,
    sync_status: Callable[[], str] | None = None,
    on_sync: Callable[[], None] | None = None,
) -> GenesisConfig:
    """Keyboard-driven wizard selecting theme, tone, run length, and seed."""
    rng = Rng(default_seed)
    seen: set[str] = {s.strip().lower() for s in (avoid or ()) if s and s.strip()}
    themes = roll_seed_themes(rng, 8, exclude=seen)
    seen.update(name.lower() for name, _ in themes)

    has_ai = provider is not None
    ai_generated = False
    ai_roll = 0
    status_note = ""
    theme = themes[0][0]
    surprise = False
    tick = 0
    cursor = 0

    def _draw_status(t: int, note: str) -> None:
        cur_u = refresh_universes() if refresh_universes is not None else list(universes)
        s_lbl = sync_status() if sync_status is not None else ""
        render_genesis_theme_screen(
            screen,
            themes,
            tick=t,
            has_ai=has_ai,
            ai_generated=ai_generated,
            status_note=note,
            saved_universes=len(cur_u),
            sync_label=s_lbl,
            cursor=cursor,
        )

    while True:
        def _draw_theme(t: int, _note: str = status_note) -> None:
            _draw_status(t, _note)

        key, tick = wait_animated_key(screen, _draw_theme, start_tick=tick)
        key = menu_key(key)
        if key == "Q":
            ask_to_leave(screen)
            continue
        cur_u = refresh_universes() if refresh_universes is not None else list(universes)
        s_lbl = sync_status() if sync_status is not None else ""
        rows = _theme_rows(themes, has_ai=has_ai, saved_universes=len(cur_u), sync_label=s_lbl)
        cursor = min(cursor, len(rows) - 1)
        moved = move_cursor(key, cursor, len(rows))
        if moved is not None:
            cursor = moved
            continue
        if key in ("ENTER", " "):
            key = rows[cursor][0]
        if key == "s" and (cur_u or s_lbl):
            chosen_id, tick = pick_universe(
                screen,
                cur_u,
                tick=tick,
                refresh=refresh_universes,
                sync_status=sync_status,
                on_sync=on_sync,
            )
            if chosen_id is not None:
                latest_u = refresh_universes() if refresh_universes is not None else cur_u
                chosen = next(
                    (u for u in latest_u if str(u.get("universe_id")) == chosen_id),
                    latest_u[0] if latest_u else {"universe_id": chosen_id},
                )
                wc = (
                    chosen.get("world_concept")
                    if isinstance(chosen.get("world_concept"), dict)
                    else {}
                )
                return GenesisConfig(
                    theme=str(chosen.get("name", chosen_id)),
                    tone=str(wc.get("tone", "grim")),
                    run_length="standard",
                    seed=int(chosen.get("seed", default_seed)),
                    universe_id=chosen_id,
                )
            continue
        if key == "n":
            fresh = roll_seed_themes(rng, 8, exclude=seen)
            if len(fresh) < 8:
                seen = {name.lower() for name, _ in themes}
                fresh = roll_seed_themes(rng, 8, exclude=seen)
            themes = fresh
            seen.update(name.lower() for name, _ in themes)
            ai_generated = False
            status_note = "Rolled 8 fresh themes."
            continue
        if key == "i":
            if provider is None:
                fresh = roll_seed_themes(rng, 8, exclude=seen)
                themes = fresh
                seen.update(name.lower() for name, _ in themes)
                ai_generated = False
                status_note = "Offline — rolled 8 fresh procedural themes."
                continue
            ai_roll += 1
            ideas, note, tick = _brainstorm_themes_ai(
                screen,
                _draw_status,
                provider,
                budget,
                avoid=seen,
                seed=default_seed,
                roll=ai_roll,
                start_tick=tick,
            )
            status_note = note
            if ideas:
                if len(ideas) < 8:
                    pad_exclude = seen | {name.lower() for name, _ in ideas}
                    ideas.extend(roll_seed_themes(rng, 8 - len(ideas), exclude=pad_exclude))
                themes = ideas[:8]
                seen.update(name.lower() for name, _ in themes)
                ai_generated = True
            continue
        if key == "r":
            surprise = True
            if provider is not None:
                theme = SURPRISE_THEME
            else:
                fresh_one = roll_seed_themes(rng, 1, exclude=seen)
                theme = fresh_one[0][0] if fresh_one else themes[0][0]
            break
        if key == "t":
            custom = prompt_line(screen, "Custom World Theme", "Describe your world in a line:")
            if custom:
                ok, _ = check_content_ceiling(custom)
                theme = custom if ok else themes[0][0]
                break
            continue
        if len(key) == 1 and key in _THEME_LETTERS:
            idx = _THEME_LETTERS.index(key)
            if idx < len(themes):
                theme = themes[idx][0]
                break

    # Tone selection (D-20).
    tone, tick = pick_tone(screen, tick=tick)

    # Run length selection (D-21).
    picked, tick = pick_option(
        screen,
        "Target Run Length",
        ("Short (3-5 h)", "Standard (6-10 h)", "Long (12+ h)"),
        shortcuts="123",
        heading="How long is the adventure?",
        cursor=RUN_LENGTHS.index("standard"),
        escape=RUN_LENGTHS.index("standard"),
        can_quit=True,
        tick=tick,
    )
    run_length = RUN_LENGTHS[picked]

    return GenesisConfig(
        theme=theme,
        tone=tone,
        run_length=run_length,
        seed=default_seed,
        surprise=surprise,
    )
