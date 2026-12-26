"""Stock ruleset 'The Old Law' — core physics module (Rules API v1)."""

from __future__ import annotations

from udom_api import Ctx, Rng, Snapshot, clamp, ops

META = {
    "api_version": 1,
    "name": "The Old Law",
    "summary": "Balanced dark-fantasy baseline ruleset bundled with Unwritten Domains.",
}

_XP_TABLE = [
    0,
    30,
    75,
    140,
    230,
    350,
    500,
    690,
    920,
    1200,
    1540,
    1940,
    2400,
    2940,
    3560,
    4270,
    5080,
    6000,
    7040,
    8200,
]


def _make_stats() -> list[dict]:
    return [
        {
            "id": "str",
            "name": "Strength",
            "abbr": "St",
            "min": 1,
            "max": 99,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "dex",
            "name": "Dexterity",
            "abbr": "Dx",
            "min": 1,
            "max": 99,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "con",
            "name": "Constitution",
            "abbr": "Co",
            "min": 1,
            "max": 99,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "int",
            "name": "Intelligence",
            "abbr": "In",
            "min": 1,
            "max": 99,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "wil",
            "name": "Willpower",
            "abbr": "Wi",
            "min": 1,
            "max": 99,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "cha",
            "name": "Charisma",
            "abbr": "Ch",
            "min": 1,
            "max": 99,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "hp",
            "name": "Vitality",
            "abbr": "HP",
            "min": 0,
            "max": 9999,
            "display": "current_max",
            "max_stat": "hp_max",
            "scales_with_power": True,
        },
        {
            "id": "hp_max",
            "name": "Max Vitality",
            "abbr": "MH",
            "min": 1,
            "max": 9999,
            "display": "hidden",
            "scales_with_power": True,
        },
        {
            "id": "pp",
            "name": "Spirit",
            "abbr": "PP",
            "min": 0,
            "max": 999,
            "display": "current_max",
            "max_stat": "pp_max",
            "scales_with_power": False,
        },
        {
            "id": "pp_max",
            "name": "Max Spirit",
            "abbr": "MP",
            "min": 0,
            "max": 999,
            "display": "hidden",
            "scales_with_power": False,
        },
        {
            "id": "level",
            "name": "Level",
            "abbr": "Lv",
            "min": 1,
            "max": 50,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "xp",
            "name": "Experience",
            "abbr": "XP",
            "min": 0,
            "max": 9999999,
            "display": "value",
            "scales_with_power": False,
        },
        {
            "id": "gold",
            "name": "Gold",
            "abbr": "Au",
            "min": 0,
            "max": 9999999,
            "display": "value",
            "scales_with_power": False,
        },
    ]


def _make_terrain() -> list[dict]:
    return [
        {
            "id": "floor",
            "glyph": ".",
            "color": "grey",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["indoor"],
        },
        {
            "id": "wall",
            "glyph": "#",
            "color": "white",
            "passable": False,
            "transparent": False,
            "move_cost": 0,
            "tags": ["solid"],
        },
        {
            "id": "cave_floor",
            "glyph": ".",
            "color": "yellow",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["cave"],
        },
        {
            "id": "cave_wall",
            "glyph": "#",
            "color": "brown",
            "passable": False,
            "transparent": False,
            "move_cost": 0,
            "tags": ["solid", "cave"],
        },
        {
            "id": "door_closed",
            "glyph": "+",
            "color": "yellow",
            "passable": False,
            "transparent": False,
            "move_cost": 100,
            "tags": ["door", "closed"],
        },
        {
            "id": "door_open",
            "glyph": "/",
            "color": "yellow",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["door", "open"],
        },
        {
            "id": "stairs_down",
            "glyph": ">",
            "color": "cyan",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["stairs", "down"],
        },
        {
            "id": "stairs_up",
            "glyph": "<",
            "color": "cyan",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["stairs", "up"],
        },
        {
            "id": "altar",
            "glyph": "_",
            "color": "magenta",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["altar", "sacred"],
        },
        {
            "id": "water",
            "glyph": "~",
            "color": "blue",
            "passable": False,
            "transparent": True,
            "move_cost": 200,
            "tags": ["liquid", "water"],
        },
        {
            "id": "lava",
            "glyph": "~",
            "color": "red",
            "passable": True,
            "transparent": True,
            "move_cost": 120,
            "tags": ["liquid", "hazard", "fire"],
        },
        {
            "id": "grass",
            "glyph": ".",
            "color": "green",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["overworld"],
        },
        {
            "id": "forest",
            "glyph": "T",
            "color": "green",
            "passable": True,
            "transparent": False,
            "move_cost": 130,
            "tags": ["overworld", "trees"],
        },
        {
            "id": "hills",
            "glyph": "^",
            "color": "yellow",
            "passable": True,
            "transparent": True,
            "move_cost": 140,
            "tags": ["overworld"],
        },
        {
            "id": "mountain",
            "glyph": "M",
            "color": "white",
            "passable": False,
            "transparent": False,
            "move_cost": 0,
            "tags": ["overworld", "solid"],
        },
        {
            "id": "swamp",
            "glyph": '"',
            "color": "green",
            "passable": True,
            "transparent": True,
            "move_cost": 150,
            "tags": ["overworld", "wet"],
        },
        {
            "id": "sand",
            "glyph": ":",
            "color": "yellow",
            "passable": True,
            "transparent": True,
            "move_cost": 110,
            "tags": ["overworld"],
        },
        {
            "id": "road",
            "glyph": "=",
            "color": "white",
            "passable": True,
            "transparent": True,
            "move_cost": 80,
            "tags": ["overworld", "road"],
        },
        {
            "id": "town_gate",
            "glyph": "O",
            "color": "yellow",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["overworld", "entrance", "town"],
        },
        {
            "id": "dungeon_entrance",
            "glyph": ">",
            "color": "red",
            "passable": True,
            "transparent": True,
            "move_cost": 100,
            "tags": ["overworld", "entrance", "dungeon"],
        },
    ]


def _make_items() -> list[dict]:
    return [
        # Weapons (10)
        {
            "id": "dagger",
            "name": "Rusty Dagger",
            "glyph": "/",
            "color": "white",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon", "light"],
            "stats": {"dmg_min": 2, "dmg_max": 5, "to_hit": 2, "value": 12},
        },
        {
            "id": "short_sword",
            "name": "Short Sword",
            "glyph": "/",
            "color": "cyan",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon"],
            "stats": {"dmg_min": 3, "dmg_max": 7, "to_hit": 1, "value": 30},
        },
        {
            "id": "long_sword",
            "name": "Long Sword",
            "glyph": "/",
            "color": "white",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon"],
            "stats": {"dmg_min": 4, "dmg_max": 9, "to_hit": 1, "value": 55},
        },
        {
            "id": "hand_axe",
            "name": "Hand Axe",
            "glyph": "(",
            "color": "brown",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon"],
            "stats": {"dmg_min": 3, "dmg_max": 8, "to_hit": 0, "value": 35},
        },
        {
            "id": "battle_axe",
            "name": "Battle Axe",
            "glyph": "(",
            "color": "red",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon", "heavy"],
            "stats": {"dmg_min": 6, "dmg_max": 12, "to_hit": 0, "value": 90},
        },
        {
            "id": "mace",
            "name": "Iron Mace",
            "glyph": ")",
            "color": "grey",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon", "blunt"],
            "stats": {"dmg_min": 4, "dmg_max": 8, "to_hit": 0, "value": 45},
        },
        {
            "id": "spear",
            "name": "Ash Spear",
            "glyph": "/",
            "color": "yellow",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon", "throwable"],
            "stats": {"dmg_min": 3, "dmg_max": 8, "to_hit": 1, "range": 5, "value": 32},
        },
        {
            "id": "oak_staff",
            "name": "Oak Staff",
            "glyph": "/",
            "color": "brown",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon", "focus"],
            "stats": {"dmg_min": 2, "dmg_max": 5, "int_bonus": 2, "value": 28},
        },
        {
            "id": "short_bow",
            "name": "Short Bow",
            "glyph": "}",
            "color": "brown",
            "category": "weapon",
            "slot": "missile",
            "tags": ["weapon", "ranged"],
            "stats": {"dmg_min": 3, "dmg_max": 6, "to_hit": 1, "range": 7, "value": 45},
        },
        {
            "id": "ember_blade",
            "name": "Ember Blade",
            "glyph": "/",
            "color": "red",
            "category": "weapon",
            "slot": "main_hand",
            "tags": ["weapon", "fire", "magic"],
            "stats": {"dmg_min": 5, "dmg_max": 11, "to_hit": 2, "value": 160},
        },
        # Missiles (3)
        {
            "id": "iron_arrow",
            "name": "Iron Arrow",
            "glyph": "-",
            "color": "grey",
            "category": "missile",
            "slot": "missile",
            "tags": ["ammo", "throwable"],
            "stats": {"dmg_min": 2, "dmg_max": 5, "range": 7, "value": 3},
        },
        {
            "id": "throwing_knife",
            "name": "Throwing Knife",
            "glyph": "-",
            "color": "cyan",
            "category": "missile",
            "slot": "missile",
            "tags": ["ammo", "throwable"],
            "stats": {"dmg_min": 3, "dmg_max": 6, "range": 6, "value": 8},
        },
        {
            "id": "sling_stone",
            "name": "Sling Stone",
            "glyph": "*",
            "color": "grey",
            "category": "missile",
            "slot": "missile",
            "tags": ["ammo", "throwable"],
            "stats": {"dmg_min": 1, "dmg_max": 4, "range": 6, "value": 1},
        },
        # Armor & Shields (9)
        {
            "id": "cloth_robe",
            "name": "Cloth Robe",
            "glyph": "[",
            "color": "blue",
            "category": "armor",
            "slot": "body",
            "tags": ["armor"],
            "stats": {"armor": 1, "wil_bonus": 1, "value": 18},
        },
        {
            "id": "leather_armor",
            "name": "Leather Armor",
            "glyph": "[",
            "color": "brown",
            "category": "armor",
            "slot": "body",
            "tags": ["armor"],
            "stats": {"armor": 3, "value": 40},
        },
        {
            "id": "chain_mail",
            "name": "Chain Mail",
            "glyph": "[",
            "color": "white",
            "category": "armor",
            "slot": "body",
            "tags": ["armor", "heavy"],
            "stats": {"armor": 6, "value": 110},
        },
        {
            "id": "plate_armor",
            "name": "Obsidian Plate",
            "glyph": "[",
            "color": "magenta",
            "category": "armor",
            "slot": "body",
            "tags": ["armor", "heavy"],
            "stats": {"armor": 9, "value": 240},
        },
        {
            "id": "wooden_shield",
            "name": "Wooden Shield",
            "glyph": ")",
            "color": "brown",
            "category": "shield",
            "slot": "off_hand",
            "tags": ["shield"],
            "stats": {"armor": 2, "value": 25},
        },
        {
            "id": "iron_shield",
            "name": "Iron Shield",
            "glyph": ")",
            "color": "grey",
            "category": "shield",
            "slot": "off_hand",
            "tags": ["shield"],
            "stats": {"armor": 4, "value": 65},
        },
        {
            "id": "leather_cap",
            "name": "Leather Cap",
            "glyph": "[",
            "color": "brown",
            "category": "armor",
            "slot": "head",
            "tags": ["armor"],
            "stats": {"armor": 1, "value": 15},
        },
        {
            "id": "iron_helm",
            "name": "Iron Helm",
            "glyph": "[",
            "color": "white",
            "category": "armor",
            "slot": "head",
            "tags": ["armor"],
            "stats": {"armor": 3, "value": 55},
        },
        {
            "id": "travel_boots",
            "name": "Travel Boots",
            "glyph": "[",
            "color": "brown",
            "category": "armor",
            "slot": "feet",
            "tags": ["armor"],
            "stats": {"armor": 1, "dex_bonus": 1, "value": 24},
        },
        # Jewelry (6)
        {
            "id": "ring_might",
            "name": "Ring of Might",
            "glyph": "=",
            "color": "red",
            "category": "ring",
            "slot": "ring_l",
            "tags": ["jewelry"],
            "stats": {"str_bonus": 2, "value": 95},
        },
        {
            "id": "ring_grace",
            "name": "Ring of Grace",
            "glyph": "=",
            "color": "green",
            "category": "ring",
            "slot": "ring_r",
            "tags": ["jewelry"],
            "stats": {"dex_bonus": 2, "value": 95},
        },
        {
            "id": "ring_ward",
            "name": "Ring of Warding",
            "glyph": "=",
            "color": "cyan",
            "category": "ring",
            "slot": "ring_l",
            "tags": ["jewelry"],
            "stats": {"armor": 2, "value": 110},
        },
        {
            "id": "amulet_health",
            "name": "Amulet of Vitality",
            "glyph": '"',
            "color": "green",
            "category": "amulet",
            "slot": "neck",
            "tags": ["jewelry"],
            "stats": {"con_bonus": 2, "value": 120},
        },
        {
            "id": "amulet_focus",
            "name": "Amulet of Spirit",
            "glyph": '"',
            "color": "blue",
            "category": "amulet",
            "slot": "neck",
            "tags": ["jewelry"],
            "stats": {"wil_bonus": 2, "value": 120},
        },
        {
            "id": "iron_greaves",
            "name": "Iron Greaves",
            "glyph": "[",
            "color": "grey",
            "category": "armor",
            "slot": "feet",
            "tags": ["armor"],
            "stats": {"armor": 2, "value": 50},
        },
        # Consumables: Potions (6)
        {
            "id": "healing_potion",
            "name": "Healing Potion",
            "glyph": "!",
            "color": "red",
            "category": "potion",
            "slot": None,
            "tags": ["consumable", "healing"],
            "stats": {"heal_hp": 14, "value": 25},
        },
        {
            "id": "greater_healing",
            "name": "Elixir of Mending",
            "glyph": "!",
            "color": "magenta",
            "category": "potion",
            "slot": None,
            "tags": ["consumable", "healing"],
            "stats": {"heal_hp": 32, "value": 70},
        },
        {
            "id": "spirit_potion",
            "name": "Spirit Tonic",
            "glyph": "!",
            "color": "blue",
            "category": "potion",
            "slot": None,
            "tags": ["consumable", "mana"],
            "stats": {"heal_pp": 12, "value": 30},
        },
        {
            "id": "antidote",
            "name": "Pale Antidote",
            "glyph": "!",
            "color": "green",
            "category": "potion",
            "slot": None,
            "tags": ["consumable", "cure"],
            "stats": {"cure": 1, "value": 22},
        },
        {
            "id": "haste_potion",
            "name": "Quicksilver Draught",
            "glyph": "!",
            "color": "cyan",
            "category": "potion",
            "slot": None,
            "tags": ["consumable", "buff"],
            "stats": {"grant_status_hasted": 12, "value": 60},
        },
        {
            "id": "bless_potion",
            "name": "Holy Water",
            "glyph": "!",
            "color": "yellow",
            "category": "potion",
            "slot": None,
            "tags": ["consumable", "holy"],
            "stats": {"grant_status_blessed": 15, "value": 45},
        },
        # Scrolls & Food (6)
        {
            "id": "scroll_flame",
            "name": "Scroll of Cinders",
            "glyph": "?",
            "color": "red",
            "category": "scroll",
            "slot": None,
            "tags": ["consumable", "scroll"],
            "stats": {"aoe_dmg": 12, "value": 48},
        },
        {
            "id": "scroll_reveal",
            "name": "Scroll of Sight",
            "glyph": "?",
            "color": "cyan",
            "category": "scroll",
            "slot": None,
            "tags": ["consumable", "scroll"],
            "stats": {"reveal_radius": 12, "value": 35},
        },
        {
            "id": "scroll_ward",
            "name": "Scroll of Iron Skin",
            "glyph": "?",
            "color": "white",
            "category": "scroll",
            "slot": None,
            "tags": ["consumable", "scroll"],
            "stats": {"grant_status_blessed": 10, "value": 40},
        },
        {
            "id": "ration",
            "name": "Dry Ration",
            "glyph": "%",
            "color": "brown",
            "category": "food",
            "slot": None,
            "tags": ["consumable", "food"],
            "stats": {"heal_hp": 6, "value": 8},
        },
        {
            "id": "bread_loaf",
            "name": "Hard Bread",
            "glyph": "%",
            "color": "yellow",
            "category": "food",
            "slot": None,
            "tags": ["consumable", "food"],
            "stats": {"heal_hp": 4, "value": 5},
        },
        {
            "id": "gold_pouch",
            "name": "Coin Pouch",
            "glyph": "$",
            "color": "yellow",
            "category": "treasure",
            "slot": None,
            "tags": ["consumable", "gold"],
            "stats": {"gold_amount": 25, "value": 25},
        },
    ]


def _mon(
    mid: str,
    name: str,
    glyph: str,
    color: str,
    danger: int,
    hp: int,
    str_v: int,
    dex_v: int,
    dmg: int,
    xp: int,
    ai: str,
    tags: list[str],
    armor: int = 0,
    speed_v: int = 100,
) -> dict:
    return {
        "id": mid,
        "name": name,
        "glyph": glyph,
        "color": color,
        "danger": danger,
        "ai": ai,
        "faction": "peaceful" if ai == "peaceful" else "hostile",
        "tags": tags,
        "stats": {
            "hp": hp,
            "hp_max": hp,
            "str": str_v,
            "dex": dex_v,
            "con": max(4, 5 + danger),
            "int": 6,
            "wil": 6,
            "cha": 4,
            "atk": dmg,
            "armor": armor,
            "speed": speed_v,
            "xp_value": xp,
            "danger": danger,
            "level": max(1, danger),
        },
    }


def _make_monsters() -> list[dict]:
    return [
        _mon(
            "cave_rat",
            "Cave Rat",
            "r",
            "brown",
            1,
            7,
            5,
            10,
            3,
            12,
            "chase",
            ["beast", "vermin"],
            0,
            100,
        ),
        _mon(
            "goblin_scout",
            "Goblin Scout",
            "g",
            "green",
            1,
            9,
            6,
            11,
            3,
            16,
            "flee_low_hp",
            ["humanoid", "goblin"],
            0,
            105,
        ),
        _mon(
            "kobold_slinger",
            "Kobold Slinger",
            "k",
            "yellow",
            1,
            8,
            5,
            12,
            3,
            18,
            "ranged_kite",
            ["humanoid", "ranged"],
            0,
            100,
        ),
        _mon(
            "wild_dog",
            "Ash Hound",
            "d",
            "brown",
            2,
            11,
            7,
            11,
            4,
            20,
            "pack",
            ["beast", "pack"],
            0,
            110,
        ),
        _mon(
            "giant_beetle",
            "Carrion Beetle",
            "b",
            "grey",
            2,
            14,
            7,
            7,
            4,
            22,
            "wander",
            ["insect"],
            2,
            85,
        ),
        _mon(
            "skeleton",
            "Risen Skeleton",
            "s",
            "white",
            2,
            12,
            8,
            9,
            5,
            25,
            "chase",
            ["undead"],
            1,
            95,
        ),
        _mon(
            "goblin_archer",
            "Goblin Archer",
            "g",
            "cyan",
            3,
            13,
            6,
            13,
            5,
            30,
            "ranged_kite",
            ["humanoid", "goblin", "ranged"],
            1,
            105,
        ),
        _mon("ghoul", "Hungry Ghoul", "z", "green", 3, 18, 9, 9, 6, 36, "chase", ["undead"], 1, 95),
        _mon(
            "cave_wolf",
            "Pale Wolf",
            "w",
            "white",
            3,
            16,
            9,
            12,
            6,
            34,
            "pack",
            ["beast", "pack"],
            1,
            115,
        ),
        _mon(
            "orc_raider",
            "Orc Raider",
            "o",
            "red",
            4,
            24,
            12,
            9,
            7,
            45,
            "chase",
            ["humanoid", "orc"],
            2,
            100,
        ),
        _mon(
            "fungus_crawler",
            "Spore Stalker",
            "f",
            "magenta",
            4,
            20,
            8,
            8,
            6,
            42,
            "wander",
            ["plant", "poison"],
            1,
            80,
        ),
        _mon(
            "bandit_cutthroat",
            "Ash Bandit",
            "h",
            "yellow",
            4,
            21,
            10,
            12,
            7,
            44,
            "flee_low_hp",
            ["humanoid"],
            2,
            105,
        ),
        _mon(
            "dark_archer",
            "Dusk Bowman",
            "h",
            "blue",
            5,
            22,
            8,
            14,
            8,
            55,
            "ranged_kite",
            ["humanoid", "ranged"],
            2,
            105,
        ),
        _mon(
            "wight", "Barrow Wight", "W", "cyan", 5, 30, 12, 10, 9, 65, "chase", ["undead"], 3, 100
        ),
        _mon(
            "fire_imp",
            "Ember Imp",
            "i",
            "red",
            6,
            26,
            9,
            15,
            9,
            72,
            "ranged_kite",
            ["demon", "fire", "ranged"],
            2,
            120,
        ),
        _mon(
            "cave_troll",
            "Stone Troll",
            "T",
            "green",
            6,
            46,
            16,
            8,
            11,
            85,
            "chase",
            ["giant", "regen"],
            3,
            85,
        ),
        _mon(
            "shadow_hound",
            "Shadow Hound",
            "d",
            "magenta",
            7,
            34,
            13,
            14,
            10,
            95,
            "pack",
            ["beast", "pack", "shadow"],
            2,
            120,
        ),
        _mon(
            "orc_champion",
            "Orc Warlord",
            "O",
            "red",
            7,
            50,
            17,
            11,
            12,
            110,
            "chase",
            ["humanoid", "orc"],
            4,
            100,
        ),
        _mon(
            "cultist_mage",
            "Veil Acolyte",
            "c",
            "magenta",
            8,
            36,
            10,
            13,
            12,
            125,
            "ranged_kite",
            ["humanoid", "caster", "ranged"],
            2,
            105,
        ),
        _mon(
            "wraith",
            "Cold Wraith",
            "W",
            "blue",
            8,
            42,
            14,
            14,
            13,
            140,
            "chase",
            ["undead", "ethereal"],
            3,
            115,
        ),
        _mon(
            "iron_golem",
            "Iron Warden",
            "G",
            "white",
            9,
            70,
            20,
            7,
            14,
            165,
            "wander",
            ["construct"],
            6,
            75,
        ),
        _mon(
            "flame_drake",
            "Cinder Drake",
            "D",
            "red",
            10,
            68,
            19,
            13,
            15,
            200,
            "ranged_kite",
            ["dragon", "fire", "ranged"],
            5,
            110,
        ),
        _mon(
            "bone_knight",
            "Hollow Knight",
            "K",
            "white",
            11,
            80,
            21,
            12,
            16,
            240,
            "chase",
            ["undead", "elite"],
            6,
            100,
        ),
        _mon(
            "void_stalker",
            "Rift Stalker",
            "V",
            "magenta",
            13,
            95,
            23,
            17,
            19,
            320,
            "pack",
            ["demon", "pack", "shadow"],
            5,
            125,
        ),
        _mon(
            "ashen_wyrm",
            "Ashen Wyrm",
            "D",
            "magenta",
            15,
            140,
            28,
            14,
            23,
            500,
            "chase",
            ["dragon", "boss", "fire"],
            7,
            105,
        ),
    ]


def define() -> dict:
    """Static world definition for The Old Law."""
    return {
        "stats": _make_stats(),
        "life_stat": "hp",
        "terrain": _make_terrain(),
        "damage_kinds": ["physical", "fire", "cold", "lightning", "poison", "arcane", "holy"],
        "statuses": [
            {"id": "poisoned", "name": "Poisoned", "max_turns": 50, "tags": ["harmful"]},
            {"id": "bleeding", "name": "Bleeding", "max_turns": 20, "tags": ["harmful"]},
            {"id": "burning", "name": "Burning", "max_turns": 15, "tags": ["harmful", "fire"]},
            {"id": "stunned", "name": "Stunned", "max_turns": 5, "tags": ["harmful", "cc"]},
            {"id": "blessed", "name": "Blessed", "max_turns": 60, "tags": ["beneficial"]},
            {"id": "cursed", "name": "Cursed", "max_turns": 60, "tags": ["harmful"]},
            {"id": "hasted", "name": "Hasted", "max_turns": 40, "tags": ["beneficial"]},
            {"id": "weakened", "name": "Weakened", "max_turns": 30, "tags": ["harmful"]},
        ],
        "slots": [
            "head",
            "body",
            "main_hand",
            "off_hand",
            "ring_l",
            "ring_r",
            "neck",
            "feet",
            "missile",
        ],
        "races": [
            {
                "id": "human",
                "name": "Human",
                "desc": "Adaptable wanderers of the old roads.",
                "stat_mods": {"str": 1, "dex": 1, "con": 1, "int": 1, "wil": 1, "cha": 1},
                "traits": ["adaptable"],
            },
            {
                "id": "dwarf",
                "name": "Dwarf",
                "desc": "Stout delvers forged by stone and fire.",
                "stat_mods": {"str": 2, "dex": -1, "con": 3, "wil": 1, "cha": -1},
                "traits": ["sturdy"],
            },
            {
                "id": "elf",
                "name": "Elf",
                "desc": "Swift eyes beneath fading canopies.",
                "stat_mods": {"str": -1, "dex": 3, "con": -1, "int": 2, "wil": 1},
                "traits": ["swift"],
            },
            {
                "id": "orc",
                "name": "Orc",
                "desc": "Fierce survivors of ash and iron.",
                "stat_mods": {"str": 3, "con": 2, "int": -2, "cha": -1},
                "traits": ["feral"],
            },
        ],
        "classes": [
            {
                "id": "fighter",
                "name": "Fighter",
                "desc": "Steel, grit, and unyielding nerve.",
                "stat_mods": {"str": 3, "con": 2, "hp_max": 8},
                "starting_kit": [
                    "short_sword",
                    "wooden_shield",
                    "leather_armor",
                    "healing_potion",
                    "ration",
                ],
                "abilities": ["power_strike", "second_wind"],
            },
            {
                "id": "archer",
                "name": "Archer",
                "desc": "Deadly shots and quick footing.",
                "stat_mods": {"dex": 4, "str": 1, "hp_max": 4},
                "starting_kit": [
                    "dagger",
                    "short_bow",
                    "iron_arrow",
                    "iron_arrow",
                    "iron_arrow",
                    "leather_armor",
                    "healing_potion",
                ],
                "abilities": ["piercing_shot", "second_wind"],
            },
            {
                "id": "wizard",
                "name": "Wizard",
                "desc": "Scholar of cinder and raw will.",
                "stat_mods": {"int": 4, "wil": 2, "pp_max": 12, "hp_max": 0},
                "starting_kit": [
                    "oak_staff",
                    "cloth_robe",
                    "spirit_potion",
                    "healing_potion",
                    "scroll_flame",
                ],
                "abilities": ["arcane_bolt", "cinder_burst"],
            },
            {
                "id": "priest",
                "name": "Priest",
                "desc": "Keeper of quiet altars and oaths.",
                "stat_mods": {"wil": 4, "cha": 2, "pp_max": 8, "hp_max": 4},
                "starting_kit": [
                    "mace",
                    "wooden_shield",
                    "cloth_robe",
                    "bless_potion",
                    "healing_potion",
                ],
                "abilities": ["mend_wounds", "smite"],
            },
        ],
        "abilities": [
            {
                "id": "power_strike",
                "name": "Power Strike",
                "cost": {"stat": "pp", "amount": 3},
                "targeting": "adjacent",
                "range": 1,
                "radius": 0,
            },
            {
                "id": "second_wind",
                "name": "Second Wind",
                "cost": {"stat": "pp", "amount": 4},
                "targeting": "self",
                "range": 0,
                "radius": 0,
            },
            {
                "id": "piercing_shot",
                "name": "Piercing Shot",
                "cost": {"stat": "pp", "amount": 4},
                "targeting": "ray",
                "range": 7,
                "radius": 0,
            },
            {
                "id": "arcane_bolt",
                "name": "Arcane Bolt",
                "cost": {"stat": "pp", "amount": 4},
                "targeting": "any_visible",
                "range": 7,
                "radius": 0,
            },
            {
                "id": "cinder_burst",
                "name": "Cinder Burst",
                "cost": {"stat": "pp", "amount": 7},
                "targeting": "ball",
                "range": 6,
                "radius": 1,
            },
            {
                "id": "mend_wounds",
                "name": "Mend Wounds",
                "cost": {"stat": "pp", "amount": 5},
                "targeting": "self",
                "range": 0,
                "radius": 0,
            },
            {
                "id": "smite",
                "name": "Radiant Smite",
                "cost": {"stat": "pp", "amount": 5},
                "targeting": "any_visible",
                "range": 5,
                "radius": 0,
            },
        ],
        "skills": [
            {"id": "athletics", "name": "Athletics", "governing_stat": "str"},
            {"id": "stealth", "name": "Stealth", "governing_stat": "dex"},
            {"id": "endurance", "name": "Endurance", "governing_stat": "con"},
            {"id": "lore", "name": "Lore", "governing_stat": "int"},
            {"id": "perception", "name": "Perception", "governing_stat": "wil"},
            {"id": "persuasion", "name": "Persuasion", "governing_stat": "cha"},
            {"id": "survival", "name": "Survival", "governing_stat": "wil"},
            {"id": "lockpicking", "name": "Lockpicking", "governing_stat": "dex"},
        ],
        "item_categories": [
            "weapon",
            "missile",
            "armor",
            "shield",
            "ring",
            "amulet",
            "potion",
            "scroll",
            "food",
            "treasure",
        ],
        "item_templates": _make_items(),
        "monster_templates": _make_monsters(),
        "xp_table": list(_XP_TABLE),
        "piety": {"min": -100, "max": 100, "prayer_timeout": 500},
    }


def _find_by_id(items: list[dict], item_id: str) -> dict | None:
    for entry in items:
        if entry["id"] == item_id:
            return entry
    return None


def create_character(race_id: str, class_id: str, rng: Rng) -> dict:
    """Create initial stats, kit, state, and abilities for a new hero."""
    data = define()
    race = _find_by_id(data["races"], race_id) or data["races"][0]
    cls = _find_by_id(data["classes"], class_id) or data["classes"][0]
    stats: dict[str, float] = {
        "str": 10.0,
        "dex": 10.0,
        "con": 10.0,
        "int": 10.0,
        "wil": 10.0,
        "cha": 10.0,
        "level": 1.0,
        "xp": 0.0,
        "gold": float(rng.randint(15, 35)),
    }
    hp_bonus = 0.0
    pp_bonus = 0.0
    for mods in (race.get("stat_mods", {}), cls.get("stat_mods", {})):
        for k, v in mods.items():
            if k == "hp_max":
                hp_bonus += float(v)
            elif k == "pp_max":
                pp_bonus += float(v)
            else:
                stats[k] = float(clamp(stats.get(k, 10.0) + float(v), 1, 99))
    hp_max = max(14.0, 14.0 + stats["con"] * 1.4 + hp_bonus)
    pp_max = max(8.0, 4.0 + stats["wil"] * 0.9 + stats["int"] * 0.5 + pp_bonus)
    stats["hp_max"] = float(int(hp_max))
    stats["hp"] = float(int(hp_max))
    stats["pp_max"] = float(int(pp_max))
    stats["pp"] = float(int(pp_max))
    return {
        "stats": stats,
        "inventory": list(cls.get("starting_kit", ())),
        "state": {"race": race["id"], "class": cls["id"], "kills": 0, "combo": 0},
        "abilities": list(cls.get("abilities", ())),
    }


def _gear_bonuses(e: Snapshot) -> dict[str, float]:
    armor = 0.0
    to_hit = 0.0
    dmg_min = 0.0
    dmg_max = 0.0
    str_b = 0.0
    dex_b = 0.0
    con_b = 0.0
    int_b = 0.0
    wil_b = 0.0
    for slot, item in e.equipment.items():
        st = item.get("stats", {})
        armor += float(st.get("armor", 0.0))
        str_b += float(st.get("str_bonus", 0.0))
        dex_b += float(st.get("dex_bonus", 0.0))
        con_b += float(st.get("con_bonus", 0.0))
        int_b += float(st.get("int_bonus", 0.0))
        wil_b += float(st.get("wil_bonus", 0.0))
        if slot == "main_hand":
            to_hit += float(st.get("to_hit", 0.0))
            dmg_min = float(st.get("dmg_min", 0.0))
            dmg_max = float(st.get("dmg_max", 0.0))
    return {
        "armor": armor,
        "to_hit": to_hit,
        "dmg_min": dmg_min,
        "dmg_max": dmg_max,
        "str_b": str_b,
        "dex_b": dex_b,
        "con_b": con_b,
        "int_b": int_b,
        "wil_b": wil_b,
    }


def derive(e: Snapshot) -> dict:
    """Compute pure derived combat numbers for ``e``."""
    gear = _gear_bonuses(e)
    eff_str = e.stat("str", 10) + gear["str_b"]
    eff_dex = e.stat("dex", 10) + gear["dex_b"]
    eff_con = e.stat("con", 10) + gear["con_b"]
    eff_int = e.stat("int", 10) + gear["int_b"]
    eff_wil = e.stat("wil", 10) + gear["wil_b"]

    base_armor = e.stat("armor", 0) + gear["armor"]
    if e.has_status("blessed"):
        base_armor += 2.0
    if e.has_status("cursed"):
        base_armor = max(0.0, base_armor - 2.0)

    to_hit = eff_dex * 0.8 + e.stat("level", 1) + gear["to_hit"]
    if e.has_status("blessed"):
        to_hit += 2.0
    if e.has_status("weakened"):
        to_hit -= 2.0

    defense = eff_dex * 0.6 + base_armor * 1.4
    atk_bonus = max(0.0, (eff_str - 8.0) * 0.5)
    dmg_lo = gear["dmg_min"] if gear["dmg_max"] > 0 else max(1.0, e.stat("atk", 2.0) * 0.7)
    dmg_hi = gear["dmg_max"] if gear["dmg_max"] > 0 else max(2.0, e.stat("atk", 3.0) * 1.2)

    return {
        "to_hit": round(to_hit, 2),
        "defense": round(defense, 2),
        "armor": round(base_armor, 2),
        "dmg_min": max(1, int(dmg_lo + atk_bonus * 0.5)),
        "dmg_max": max(2, int(dmg_hi + atk_bonus)),
        "spell_power": round(eff_int * 0.8 + eff_wil * 0.5 + e.stat("level", 1), 2),
        "eff_con": eff_con,
        "speed": speed(e),
    }


def speed(e: Snapshot) -> int:
    """Compute energy gained per scheduler tick (100 = normal)."""
    base = int(e.stat("speed", 100.0))
    if base <= 0:
        base = 100
    if "player" in e.tags:
        base += int((e.stat("dex", 10.0) - 10.0) * 2.0)
    if e.has_status("hasted"):
        base = int(base * 1.4)
    if e.has_status("stunned"):
        base = int(base * 0.4)
    return int(clamp(base, 40, 220))


def melee(ctx: Ctx) -> list[dict]:
    """Resolve a melee strike from ``ctx.actor`` against ``ctx.target``."""
    actor = ctx.actor
    target = ctx.target
    if actor is None or target is None:
        return []
    ad = derive(actor)
    td = derive(target)
    roll = ctx.rng.roll(1, 20)
    hit_threshold = td["defense"] - ad["to_hit"] + 6.0
    if roll == 1 or (roll < 20 and roll < hit_threshold):
        return [ops.message(f"{actor.name} misses {target.name}.")]
    raw = ctx.rng.randint(ad["dmg_min"], max(ad["dmg_min"], ad["dmg_max"]))
    if roll == 20:
        raw = int(raw * 1.5) + 1
    mitigated = max(1, int(raw - td["armor"] * 0.4))
    out = [ops.damage(target.id, mitigated, "physical", actor.id)]
    if roll == 20:
        out.append(
            ops.message(f"{actor.name} lands a critical blow on {target.name} for {mitigated}!")
        )
    else:
        out.append(ops.message(f"{actor.name} hits {target.name} for {mitigated}."))
    return out


def ranged(ctx: Ctx) -> list[dict]:
    """Resolve a ranged attack using ``ctx.weapon`` or ``ctx.item``."""
    actor = ctx.actor
    target = ctx.target
    if actor is None or target is None:
        return []
    proj = ctx.item or ctx.weapon or {}
    pst = proj.get("stats", {})
    ad = derive(actor)
    td = derive(target)
    lo = max(1, int(pst.get("dmg_min", 2)))
    hi = max(lo, int(pst.get("dmg_max", 5)))
    dex_bonus = max(0, int((actor.stat("dex", 10) - 8) * 0.35))
    roll = ctx.rng.roll(1, 20)
    if roll == 1 or (roll < 20 and roll < td["defense"] - ad["to_hit"] + 7.0):
        return [ops.message(f"{actor.name}'s shot misses {target.name}.")]
    dmg = max(1, int(ctx.rng.randint(lo, hi) + dex_bonus - td["armor"] * 0.3))
    return [
        ops.damage(target.id, dmg, "physical", actor.id),
        ops.message(f"{actor.name} strikes {target.name} from afar for {dmg}."),
    ]


def ability(ctx: Ctx) -> list[dict]:
    """Resolve an active class ability."""
    actor = ctx.actor
    aid = ctx.ability_id
    if actor is None or not aid:
        return []
    data = define()
    adef = _find_by_id(data["abilities"], aid)
    if adef is None:
        return [ops.message("Unknown ability.")]
    cost_stat = str(adef["cost"]["stat"])
    cost_amt = float(adef["cost"]["amount"])
    if actor.stat(cost_stat, 0.0) < cost_amt:
        return [ops.message(f"Not enough {cost_stat.upper()} for {adef['name']}.")]

    out: list[dict] = [ops.mod_stat(actor.id, cost_stat, -cost_amt)]
    sp = derive(actor)["spell_power"]
    targets = ctx.targets or ((ctx.target,) if ctx.target is not None else ())

    if aid == "power_strike":
        if not targets:
            return [ops.message("No target adjacent.")]
        t = targets[0]
        ad = derive(actor)
        dmg = int(ctx.rng.randint(ad["dmg_min"], ad["dmg_max"]) * 1.6) + 2
        out.append(ops.damage(t.id, max(1, dmg), "physical", actor.id))
        out.append(ops.message(f"{actor.name} delivers a Power Strike on {t.name} for {dmg}!"))
    elif aid == "second_wind":
        heal_amt = int(8 + actor.stat("con", 10) * 0.6)
        out.append(ops.heal(actor.id, heal_amt, "hp"))
        out.append(ops.message(f"{actor.name} catches a second wind (+{heal_amt} HP)."))
    elif aid == "piercing_shot":
        if not targets:
            return [ops.message("No target in sight.")]
        t = targets[0]
        dmg = max(2, int(6 + actor.stat("dex", 10) * 0.7 + ctx.rng.randint(0, 4)))
        out.append(ops.damage(t.id, dmg, "physical", actor.id))
        out.append(ops.message(f"{actor.name}'s Piercing Shot hits {t.name} for {dmg}!"))
    elif aid == "arcane_bolt":
        if not targets:
            return [ops.message("No target in sight.")]
        t = targets[0]
        dmg = max(3, int(5 + sp * 0.75 + ctx.rng.randint(1, 5)))
        out.append(ops.damage(t.id, dmg, "arcane", actor.id))
        out.append(ops.message(f"An arcane bolt sears {t.name} for {dmg}!"))
    elif aid == "cinder_burst":
        for t in targets:
            dmg = max(3, int(4 + sp * 0.8 + ctx.rng.randint(1, 6)))
            out.append(ops.damage(t.id, dmg, "fire", actor.id))
            out.append(ops.add_status(t.id, "burning", 3, {"dmg": 2}))
        out.append(ops.message(f"{actor.name} unleashes a Cinder Burst!"))
    elif aid == "mend_wounds":
        heal_amt = int(10 + actor.stat("wil", 10) * 0.8)
        out.append(ops.heal(actor.id, heal_amt, "hp"))
        out.append(ops.remove_status(actor.id, "bleeding"))
        out.append(ops.message(f"{actor.name}'s wounds knit shut (+{heal_amt} HP)."))
    elif aid == "smite":
        if not targets:
            return [ops.message("No target in sight.")]
        t = targets[0]
        mult = 1.4 if t.has_tag("undead") or t.has_tag("demon") else 1.0
        dmg = max(3, int((6 + sp * 0.7 + ctx.rng.randint(1, 5)) * mult))
        out.append(ops.damage(t.id, dmg, "holy", actor.id))
        out.append(ops.message(f"Radiant light smites {t.name} for {dmg}!"))
    return out


def use_item(ctx: Ctx) -> list[dict]:
    """Use a consumable item on ``ctx.actor`` or ``ctx.targets``."""
    actor = ctx.actor
    item = ctx.item
    if actor is None or item is None:
        return []
    st = item.get("stats", {})
    out: list[dict] = []
    if "heal_hp" in st:
        amt = int(st["heal_hp"])
        out.append(ops.heal(actor.id, amt, "hp"))
        out.append(ops.message(f"{actor.name} uses {item['name']} (+{amt} HP)."))
    if "heal_pp" in st:
        amt = int(st["heal_pp"])
        out.append(ops.heal(actor.id, amt, "pp"))
        out.append(ops.message(f"{actor.name} drinks {item['name']} (+{amt} PP)."))
    if "cure" in st:
        out.append(ops.remove_status(actor.id, "poisoned"))
        out.append(ops.remove_status(actor.id, "bleeding"))
        out.append(ops.message(f"{actor.name} feels cleansed."))
    if "grant_status_hasted" in st:
        out.append(ops.add_status(actor.id, "hasted", int(st["grant_status_hasted"])))
        out.append(ops.message(f"The world slows around {actor.name}!"))
    if "grant_status_blessed" in st:
        out.append(ops.add_status(actor.id, "blessed", int(st["grant_status_blessed"])))
        out.append(ops.message(f"A quiet warmth shields {actor.name}."))
    if "gold_amount" in st:
        amt = int(st["gold_amount"])
        out.append(ops.mod_stat(actor.id, "gold", amt))
        out.append(ops.message(f"Found {amt} gold."))
    if "reveal_radius" in st and actor.pos is not None:
        out.append(ops.reveal((actor.pos[1], actor.pos[2]), int(st["reveal_radius"])))
        out.append(ops.message("Hidden paths etch themselves into memory."))
    if "aoe_dmg" in st:
        dmg = int(st["aoe_dmg"])
        for t in ctx.targets:
            out.append(ops.damage(t.id, dmg, "fire", actor.id))
        out.append(ops.message(f"{item['name']} erupts in cinders!"))
    return out


def on_turn(ctx: Ctx) -> list[dict]:
    """Process per-turn regeneration and status damage ticks."""
    actor = ctx.actor
    if actor is None:
        return []
    out: list[dict] = []
    if actor.has_status("poisoned"):
        out.append(ops.damage(actor.id, 2, "poison"))
        out.append(ops.message(f"{actor.name} suffers from poison."))
    if actor.has_status("bleeding"):
        out.append(ops.damage(actor.id, 2, "physical"))
    if actor.has_status("burning"):
        out.append(ops.damage(actor.id, 3, "fire"))
        out.append(ops.message(f"Flames lick {actor.name}."))
    if "player" in actor.tags:
        if ctx.turn % 10 == 0 and actor.stat("hp") < actor.stat("hp_max"):
            out.append(ops.heal(actor.id, 1, "hp"))
        if ctx.turn % 8 == 0 and actor.stat("pp") < actor.stat("pp_max"):
            out.append(ops.heal(actor.id, 1, "pp"))
    if actor.has_tag("regen") and ctx.turn % 4 == 0 and actor.stat("hp") < actor.stat("hp_max"):
        out.append(ops.heal(actor.id, 2, "hp"))
    return out


def on_kill(ctx: Ctx) -> list[dict]:
    """Grant XP and gold when ``ctx.actor`` slays ``ctx.target``."""
    killer = ctx.actor
    victim = ctx.target
    if killer is None or victim is None:
        return []
    xp_val = max(1, int(victim.stat("xp_value", 10.0)))
    out = [
        ops.grant_xp(killer.id, xp_val),
        ops.message(f"{victim.name} falls! (+{xp_val} XP)", "important"),
    ]
    if "player" in killer.tags:
        gold = max(0, int(victim.stat("danger", 1.0) * ctx.rng.randint(1, 5)))
        if gold > 0:
            out.append(ops.mod_stat(killer.id, "gold", gold))
    return out


def level_up(ctx: Ctx) -> list[dict]:
    """Increase stats and restore part of vitality on level-up."""
    actor = ctx.actor
    if actor is None:
        return []
    new_lvl = int(actor.stat("level", 1)) + 1
    hp_gain = 4 + int(actor.stat("con", 10) * 0.25)
    pp_gain = 2 + int(actor.stat("wil", 10) * 0.2)
    return [
        ops.set_stat(actor.id, "level", new_lvl),
        ops.mod_stat(actor.id, "hp_max", hp_gain),
        ops.heal(actor.id, hp_gain, "hp"),
        ops.mod_stat(actor.id, "pp_max", pp_gain),
        ops.heal(actor.id, pp_gain, "pp"),
        ops.message(f"Welcome to level {new_lvl}! (+{hp_gain} HP, +{pp_gain} PP)", "important"),
        ops.chronicle("level_up", f"Reached level {new_lvl}.", 0.6, ["growth"]),
    ]


def is_dead(e: Snapshot) -> bool:
    """Return ``True`` if ``e`` has zero or less vitality."""
    return e.stat("hp", 0.0) <= 0.0


def skill_check(ctx: Ctx) -> dict:
    """Resolve a d20 skill check against ``ctx.difficulty``."""
    actor = ctx.actor
    if actor is None:
        return {"success": False, "margin": -ctx.difficulty}
    stat_key = ctx.stat_or_skill or "wil"
    data = define()
    sdef = _find_by_id(data["skills"], stat_key)
    gov = sdef["governing_stat"] if sdef is not None else stat_key
    mod = int((actor.stat(gov, 10.0) - 10.0) * 0.5)
    roll = ctx.rng.roll(1, 20) + mod
    margin = roll - int(ctx.difficulty)
    return {"success": margin >= 0, "margin": margin}


def terrain_enter(ctx: Ctx) -> list[dict]:
    """Handle hazards when stepping onto special terrain."""
    actor = ctx.actor
    tid = ctx.terrain_id
    if actor is None or tid is None:
        return []
    if tid == "lava":
        return [
            ops.damage(actor.id, 6, "fire"),
            ops.add_status(actor.id, "burning", 2, {"dmg": 3}),
            ops.message(f"The lava sears {actor.name}!", "important"),
        ]
    return []


def price(ctx: Ctx) -> int:
    """Compute item trade price adjusted by actor charisma."""
    item = ctx.item or {}
    base = int(item.get("stats", {}).get("value", 10))
    cha = ctx.actor.stat("cha", 10.0) if ctx.actor is not None else 10.0
    factor = clamp(1.15 - (cha - 10.0) * 0.02, 0.7, 1.5)
    return max(1, int(round(base * factor)))
