"""Stock ruleset 'The Old Law' — core physics module (Rules API v1)."""

from __future__ import annotations

import math as maths
import re
from collections.abc import Callable

from udom_api import Ctx, Rng, Snapshot, clamp, ops

from udom.engine.luck import LUCKY_BONUS, STOCK_TRICKS, TRICKS_KEY, USUAL_LUCK, bend_roll
from udom.engine.pinnacles import pinnacle
from udom.engine.skills import (
    SPELL_CRIT_PCT_PER_RANK,
    SPELL_MISS_SHARE,
    ability_cost,
    crit_threshold,
    find_skill,
    first_aid_chance,
    ranged_skill,
    skill_ranks,
    spell_crit_factor,
    stock_skills,
)

META = {"api_version": 1, "name": "The Old Law", "summary": "Balanced dark-fantasy baseline."}
# The XP that each level needs. Who reaches the last level wins the game.
_XP_TABLE = [
    0, 30, 75, 140, 230, 350, 500, 690, 920, 1200,
    1540, 1940, 2400, 2940, 3560, 4270, 5080, 6000, 7040, 8200,
    9490, 10920, 12500, 14240, 16150, 18240, 20520, 23000, 25690, 28600,
    31740, 35120, 38750, 42640, 46800, 51240, 55970, 61000, 66340, 72000,
    78000,
]

# fmt: off
def _st(sid, name, abbr, lo, hi, disp, max_s=None, scale=False):
    r = {"id": sid, "name": name, "abbr": abbr, "min": lo, "max": hi,
         "display": disp, "scales_with_power": scale}
    if max_s:
        r["max_stat"] = max_s
    return r

def _tr(tid, glyph, color, passable, transp, cost, tags):
    return {"id": tid, "glyph": glyph, "color": color, "passable": passable,
            "transparent": transp, "move_cost": cost, "tags": tags}

# Weapons that take both hands. A world's content pack can say otherwise.
_TWO_HANDED = {"battle_axe", "oak_staff", "short_bow", "heavy_crossbow", "hand_cannon"}

def _it(iid, name, glyph, color, cat, slot, tags, stats):
    hands = {"hands": 2 if iid in _TWO_HANDED else 1} if cat == "weapon" else {}
    return {"id": iid, "name": name, "glyph": glyph, "color": color,
            "category": cat, "slot": slot, "tags": tags, "stats": stats, **hands}

def _mn(mid, name, glyph, color, danger, ai, faction, tags, stats):
    return {"id": mid, "name": name, "glyph": glyph, "color": color,
            "danger": danger, "ai": ai, "faction": faction, "tags": tags, "stats": stats}

def _make_stats() -> list[dict]:
    return [
        _st('str', 'Strength', 'St', 1, 99, 'value', None, False),
        _st('dex', 'Dexterity', 'Dx', 1, 99, 'value', None, False),
        _st('con', 'Constitution', 'Co', 1, 99, 'value', None, False),
        _st('int', 'Intelligence', 'In', 1, 99, 'value', None, False),
        _st('wil', 'Willpower', 'Wi', 1, 99, 'value', None, False),
        _st('cha', 'Charisma', 'Ch', 1, 99, 'value', None, False),
        _st('luck', 'Luck', 'Lu', 1, 99, 'value', None, False),
        _st('hp', 'Vitality', 'HP', 0, 9999, 'current_max', 'hp_max', True),
        _st('hp_max', 'Max Vitality', 'MH', 1, 9999, 'hidden', None, True),
        _st('pp', 'Spirit', 'PP', 0, 999, 'current_max', 'pp_max', False),
        _st('pp_max', 'Max Spirit', 'MP', 0, 999, 'hidden', None, False),
        _st('level', 'Level', 'Lv', 1, 50, 'value', None, False),
        _st('xp', 'Experience', 'XP', 0, 9999999, 'value', None, False),
        _st('gold', 'Gold', 'Au', 0, 9999999, 'value', None, False),
    ]

def _make_terrain() -> list[dict]:
    return [
        _tr('floor', '.', 'grey', True, True, 100, ['indoor']),
        _tr('wall', '#', 'white', False, False, 0, ['solid']),
        _tr('cave_floor', '.', 'yellow', True, True, 100, ['cave']),
        _tr('cave_wall', '#', 'brown', False, False, 0, ['solid', 'cave']),
        _tr('door_closed', '+', 'yellow', False, False, 100, ['door', 'closed']),
        _tr('door_locked', '+', 'red', False, False, 100, ['door', 'locked']),
        _tr('door_open', '/', 'yellow', True, True, 100, ['door', 'open']),
        _tr('stairs_down', '>', 'cyan', True, True, 100, ['stairs', 'down']),
        _tr('stairs_up', '<', 'cyan', True, True, 100, ['stairs', 'up']),
        _tr('altar', '_', 'magenta', True, True, 100, ['altar', 'sacred']),
        _tr('water', '~', 'blue', False, True, 200, ['liquid', 'water']),
        _tr('lava', '~', 'red', True, True, 120, ['liquid', 'hazard', 'fire']),
        _tr('grass', '.', 'green', True, True, 100, ['overworld']),
        _tr('forest', 'T', 'green', True, False, 130, ['overworld', 'trees']),
        _tr('hills', '^', 'yellow', True, True, 140, ['overworld']),
        _tr('mountain', 'M', 'white', False, False, 0, ['overworld', 'solid']),
        _tr('swamp', '"', 'green', True, True, 150, ['overworld', 'wet']),
        _tr('sand', ':', 'yellow', True, True, 110, ['overworld']),
        _tr('road', '=', 'white', True, True, 80, ['overworld', 'road']),
        _tr('town_gate', 'O', 'yellow', True, True, 100, ['overworld', 'entrance', 'town']),
        _tr('dungeon_entrance', '>', 'red', True, True, 100, ['overworld', 'entrance', 'dungeon']),
    ]

def _make_items() -> list[dict]:
    return [
        _it('dagger', 'Rusty Dagger', '/', 'white', 'weapon', 'main_hand', ['weapon', 'light'], {'dmg_min': 2, 'dmg_max': 5, 'to_hit': 2, 'value': 12}),
        _it('short_sword', 'Short Sword', '/', 'cyan', 'weapon', 'main_hand', ['weapon'], {'dmg_min': 3, 'dmg_max': 7, 'to_hit': 1, 'value': 30}),
        _it('long_sword', 'Long Sword', '/', 'white', 'weapon', 'main_hand', ['weapon'], {'dmg_min': 4, 'dmg_max': 9, 'to_hit': 1, 'value': 55}),
        _it('hand_axe', 'Hand Axe', '(', 'brown', 'weapon', 'main_hand', ['weapon'], {'dmg_min': 3, 'dmg_max': 8, 'to_hit': 0, 'value': 35}),
        _it('battle_axe', 'Battle Axe', '(', 'red', 'weapon', 'main_hand', ['weapon', 'heavy'], {'dmg_min': 6, 'dmg_max': 12, 'to_hit': 0, 'value': 90}),
        _it('mace', 'Iron Mace', ')', 'grey', 'weapon', 'main_hand', ['weapon', 'blunt'], {'dmg_min': 4, 'dmg_max': 8, 'to_hit': 0, 'value': 45}),
        _it('spear', 'Ash Spear', '/', 'yellow', 'weapon', 'main_hand', ['weapon', 'throwable', 'self_thrown'], {'dmg_min': 3, 'dmg_max': 8, 'to_hit': 1, 'range': 5, 'value': 32}),
        _it('oak_staff', 'Oak Staff', '/', 'brown', 'weapon', 'main_hand', ['weapon', 'focus'], {'dmg_min': 2, 'dmg_max': 5, 'int_bonus': 2, 'value': 28}),
        _it('sling', 'Woven Sling', '}', 'brown', 'weapon', 'ranged', ['weapon', 'ranged', 'ammo_type:light_ammo'], {'dmg_min': 1, 'dmg_max': 2, 'to_hit': 1, 'range': 7, 'value': 20}),
        _it('short_bow', 'Short Bow', '}', 'brown', 'weapon', 'ranged', ['weapon', 'ranged', 'ammo_type:arrow_ammo'], {'dmg_min': 2, 'dmg_max': 4, 'to_hit': 1, 'range': 7, 'value': 45}),
        _it('heavy_crossbow', 'Heavy Crossbow', '}', 'white', 'weapon', 'ranged', ['weapon', 'ranged', 'heavy', 'ammo_type:bolt_ammo'], {'dmg_min': 3, 'dmg_max': 6, 'to_hit': 1, 'range': 8, 'value': 95}),
        _it('hand_cannon', 'Scatter Launcher', '}', 'red', 'weapon', 'ranged', ['weapon', 'ranged', 'heavy', 'ammo_type:scatter_ammo'], {'dmg_min': 4, 'dmg_max': 7, 'to_hit': 0, 'range': 5, 'value': 120}),
        _it('ember_blade', 'Ember Blade', '/', 'red', 'weapon', 'main_hand', ['weapon', 'fire', 'magic'], {'dmg_min': 5, 'dmg_max': 11, 'to_hit': 2, 'value': 160}),
        _it('sling_stone', 'Sling Stone', '*', 'grey', 'missile', 'missile', ['ammo', 'ammo_type:light_ammo'], {'dmg_min': 1, 'dmg_max': 3, 'range': 6, 'value': 1, 'bundle': 16}),
        _it('iron_arrow', 'Iron Arrow', '-', 'grey', 'missile', 'missile', ['ammo', 'ammo_type:arrow_ammo'], {'dmg_min': 1, 'dmg_max': 3, 'range': 7, 'value': 3, 'bundle': 12}),
        _it('steel_bolt', 'Steel Bolt', '-', 'white', 'missile', 'missile', ['ammo', 'ammo_type:bolt_ammo'], {'dmg_min': 2, 'dmg_max': 4, 'range': 8, 'value': 5, 'bundle': 10}),
        _it('heavy_shot', 'Lead Shot', '*', 'red', 'missile', 'missile', ['ammo', 'expended', 'ammo_type:scatter_ammo'], {'dmg_min': 2, 'dmg_max': 5, 'range': 5, 'value': 4, 'bundle': 12}),
        _it('throwing_knife', 'Throwing Knife', '-', 'cyan', 'missile', 'missile', ['ammo', 'throwable', 'self_thrown'], {'dmg_min': 3, 'dmg_max': 6, 'range': 6, 'value': 8, 'bundle': 6}),
        _it('cloth_robe', 'Cloth Robe', '[', 'blue', 'armor', 'body', ['armor'], {'armor': 1, 'wil_bonus': 1, 'value': 18}),
        _it('leather_armor', 'Leather Armor', '[', 'brown', 'armor', 'body', ['armor'], {'armor': 3, 'value': 40}),
        _it('chain_mail', 'Chain Mail', '[', 'white', 'armor', 'body', ['armor', 'heavy'], {'armor': 6, 'value': 110}),
        _it('plate_armor', 'Obsidian Plate', '[', 'magenta', 'armor', 'body', ['armor', 'heavy'], {'armor': 9, 'value': 240}),
        _it('wooden_shield', 'Wooden Shield', ')', 'brown', 'shield', 'off_hand', ['shield'], {'armor': 2, 'value': 25}),
        _it('iron_shield', 'Iron Shield', ')', 'grey', 'shield', 'off_hand', ['shield'], {'armor': 4, 'value': 65}),
        _it('leather_cap', 'Leather Cap', '[', 'brown', 'armor', 'head', ['armor'], {'armor': 1, 'value': 15}),
        _it('iron_helm', 'Iron Helm', '[', 'white', 'armor', 'head', ['armor'], {'armor': 3, 'value': 55}),
        _it('travel_boots', 'Travel Boots', '[', 'brown', 'armor', 'feet', ['armor'], {'armor': 1, 'dex_bonus': 1, 'value': 24}),
        _it('ring_might', 'Ring of Might', '=', 'red', 'ring', 'ring_l', ['jewelry'], {'str_bonus': 2, 'value': 95}),
        _it('ring_grace', 'Ring of Grace', '=', 'green', 'ring', 'ring_r', ['jewelry'], {'dex_bonus': 2, 'value': 95}),
        _it('ring_ward', 'Ring of Warding', '=', 'cyan', 'ring', 'ring_l', ['jewelry'], {'armor': 2, 'value': 110}),
        _it('amulet_health', 'Amulet of Vitality', '"', 'green', 'amulet', 'neck', ['jewelry'], {'con_bonus': 2, 'value': 120}),
        _it('amulet_focus', 'Amulet of Spirit', '"', 'blue', 'amulet', 'neck', ['jewelry'], {'wil_bonus': 2, 'value': 120}),
        _it('iron_greaves', 'Iron Greaves', '[', 'grey', 'armor', 'feet', ['armor'], {'armor': 2, 'value': 50}),
        _it('healing_potion', 'Healing Potion', '!', 'red', 'potion', None, ['consumable', 'healing'], {'heal_hp': 14, 'value': 25}),
        _it('greater_healing', 'Elixir of Mending', '!', 'magenta', 'potion', None, ['consumable', 'healing'], {'heal_hp': 32, 'value': 70}),
        _it('spirit_potion', 'Spirit Tonic', '!', 'blue', 'potion', None, ['consumable', 'mana'], {'heal_pp': 12, 'value': 30}),
        _it('antidote', 'Pale Antidote', '!', 'green', 'potion', None, ['consumable', 'cure'], {'cure': 1, 'value': 22}),
        _it('haste_potion', 'Quicksilver Draught', '!', 'cyan', 'potion', None, ['consumable', 'buff'], {'grant_status_hasted': 12, 'value': 60}),
        _it('bless_potion', 'Holy Water', '!', 'yellow', 'potion', None, ['consumable', 'holy'], {'grant_status_blessed': 15, 'value': 45}),
        _it('scroll_flame', 'Scroll of Cinders', '?', 'red', 'scroll', None, ['consumable', 'scroll'], {'aoe_dmg': 12, 'value': 48}),
        _it('scroll_reveal', 'Scroll of Sight', '?', 'cyan', 'scroll', None, ['consumable', 'scroll'], {'reveal_radius': 12, 'value': 35}),
        _it('scroll_ward', 'Scroll of Iron Skin', '?', 'white', 'scroll', None, ['consumable', 'scroll'], {'grant_status_blessed': 10, 'value': 40}),
        _it('ration', 'Dry Ration', '%', 'brown', 'food', None, ['consumable', 'food'], {'heal_hp': 6, 'value': 8}),
        _it('bread_loaf', 'Hard Bread', '%', 'yellow', 'food', None, ['consumable', 'food'], {'heal_hp': 4, 'value': 5}),
        _it('water_flask', 'Flask of Water', '!', 'blue', 'drink', None, ['consumable', 'drink'], {'value': 5}),
        _it('spiced_cider', 'Spiced Cider', '!', 'yellow', 'drink', None, ['consumable', 'drink'], {'heal_hp': 4, 'value': 7}),
        _it('lockpick', 'Lockpick', '-', 'yellow', 'tool', None, ['tool', 'lockpick'], {'value': 6}),
        _it('gold_pouch', 'Coin Pouch', '$', 'yellow', 'treasure', None, ['consumable', 'gold'], {'gold_amount': 25, 'value': 25}),
    ]

def _make_monsters() -> list[dict]:
    return [
        _mn('cave_rat', 'Cave Rat', 'r', 'brown', 1, 'chase', 'hostile', ['beast', 'vermin'], {'hp': 7, 'hp_max': 7, 'str': 5, 'dex': 10, 'con': 6, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 3, 'armor': 0, 'speed': 100, 'xp_value': 12, 'danger': 1, 'level': 1}),
        _mn('goblin_scout', 'Goblin Scout', 'g', 'green', 1, 'flee_low_hp', 'hostile', ['humanoid', 'goblin'], {'hp': 9, 'hp_max': 9, 'str': 6, 'dex': 11, 'con': 6, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 3, 'armor': 0, 'speed': 105, 'xp_value': 16, 'danger': 1, 'level': 1}),
        _mn('kobold_slinger', 'Kobold Slinger', 'k', 'yellow', 1, 'ranged_kite', 'hostile', ['humanoid', 'ranged'], {'hp': 8, 'hp_max': 8, 'str': 5, 'dex': 12, 'con': 6, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 3, 'armor': 0, 'speed': 100, 'xp_value': 18, 'danger': 1, 'level': 1}),
        _mn('wild_dog', 'Ash Hound', 'd', 'brown', 2, 'pack', 'hostile', ['beast', 'pack', 'bleed'], {'hp': 11, 'hp_max': 11, 'str': 7, 'dex': 11, 'con': 7, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 4, 'armor': 0, 'speed': 110, 'xp_value': 20, 'danger': 2, 'level': 2}),
        _mn('giant_beetle', 'Carrion Beetle', 'b', 'grey', 2, 'wander', 'hostile', ['insect', 'poison'], {'hp': 14, 'hp_max': 14, 'str': 7, 'dex': 7, 'con': 7, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 4, 'armor': 2, 'speed': 85, 'xp_value': 22, 'danger': 2, 'level': 2}),
        _mn('skeleton', 'Risen Skeleton', 's', 'white', 2, 'chase', 'hostile', ['undead'], {'hp': 12, 'hp_max': 12, 'str': 8, 'dex': 9, 'con': 7, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 5, 'armor': 1, 'speed': 95, 'xp_value': 25, 'danger': 2, 'level': 2}),
        _mn('goblin_archer', 'Goblin Archer', 'g', 'cyan', 3, 'ranged_kite', 'hostile', ['humanoid', 'goblin', 'ranged'], {'hp': 13, 'hp_max': 13, 'str': 6, 'dex': 13, 'con': 8, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 5, 'armor': 1, 'speed': 105, 'xp_value': 30, 'danger': 3, 'level': 3}),
        _mn('ghoul', 'Hungry Ghoul', 'z', 'green', 3, 'chase', 'hostile', ['undead', 'poison'], {'hp': 18, 'hp_max': 18, 'str': 9, 'dex': 9, 'con': 8, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 6, 'armor': 1, 'speed': 95, 'xp_value': 36, 'danger': 3, 'level': 3}),
        _mn('cave_wolf', 'Pale Wolf', 'w', 'white', 3, 'pack', 'hostile', ['beast', 'pack', 'bleed'], {'hp': 16, 'hp_max': 16, 'str': 9, 'dex': 12, 'con': 8, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 6, 'armor': 1, 'speed': 115, 'xp_value': 34, 'danger': 3, 'level': 3}),
        _mn('orc_raider', 'Orc Raider', 'o', 'red', 4, 'chase', 'hostile', ['humanoid', 'orc'], {'hp': 24, 'hp_max': 24, 'str': 12, 'dex': 9, 'con': 9, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 7, 'armor': 2, 'speed': 100, 'xp_value': 45, 'danger': 4, 'level': 4}),
        _mn('fungus_crawler', 'Spore Stalker', 'f', 'magenta', 4, 'wander', 'hostile', ['plant', 'poison'], {'hp': 20, 'hp_max': 20, 'str': 8, 'dex': 8, 'con': 9, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 6, 'armor': 1, 'speed': 80, 'xp_value': 42, 'danger': 4, 'level': 4}),
        _mn('bandit_cutthroat', 'Ash Bandit', 'h', 'yellow', 4, 'flee_low_hp', 'hostile', ['humanoid', 'bleed'], {'hp': 21, 'hp_max': 21, 'str': 10, 'dex': 12, 'con': 9, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 7, 'armor': 2, 'speed': 105, 'xp_value': 44, 'danger': 4, 'level': 4}),
        _mn('dark_archer', 'Dusk Bowman', 'h', 'blue', 5, 'ranged_kite', 'hostile', ['humanoid', 'ranged'], {'hp': 22, 'hp_max': 22, 'str': 8, 'dex': 14, 'con': 10, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 8, 'armor': 2, 'speed': 105, 'xp_value': 55, 'danger': 5, 'level': 5}),
        _mn('wight', 'Barrow Wight', 'W', 'cyan', 5, 'chase', 'hostile', ['undead'], {'hp': 30, 'hp_max': 30, 'str': 12, 'dex': 10, 'con': 10, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 9, 'armor': 3, 'speed': 100, 'xp_value': 65, 'danger': 5, 'level': 5}),
        _mn('fire_imp', 'Ember Imp', 'i', 'red', 6, 'ranged_kite', 'hostile', ['demon', 'fire', 'ranged'], {'hp': 26, 'hp_max': 26, 'str': 9, 'dex': 15, 'con': 11, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 9, 'armor': 2, 'speed': 120, 'xp_value': 72, 'danger': 6, 'level': 6}),
        _mn('cave_troll', 'Stone Troll', 'T', 'green', 6, 'chase', 'hostile', ['giant', 'regen'], {'hp': 46, 'hp_max': 46, 'str': 16, 'dex': 8, 'con': 11, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 11, 'armor': 3, 'speed': 85, 'xp_value': 85, 'danger': 6, 'level': 6}),
        _mn('shadow_hound', 'Shadow Hound', 'd', 'magenta', 7, 'pack', 'hostile', ['beast', 'pack', 'shadow', 'bleed'], {'hp': 34, 'hp_max': 34, 'str': 13, 'dex': 14, 'con': 12, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 10, 'armor': 2, 'speed': 120, 'xp_value': 95, 'danger': 7, 'level': 7}),
        _mn('orc_champion', 'Orc Warlord', 'O', 'red', 7, 'chase', 'hostile', ['humanoid', 'orc'], {'hp': 50, 'hp_max': 50, 'str': 17, 'dex': 11, 'con': 12, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 12, 'armor': 4, 'speed': 100, 'xp_value': 110, 'danger': 7, 'level': 7}),
        _mn('cultist_mage', 'Veil Acolyte', 'c', 'magenta', 8, 'ranged_kite', 'hostile', ['humanoid', 'caster', 'ranged'], {'hp': 36, 'hp_max': 36, 'str': 10, 'dex': 13, 'con': 13, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 12, 'armor': 2, 'speed': 105, 'xp_value': 125, 'danger': 8, 'level': 8}),
        _mn('wraith', 'Cold Wraith', 'W', 'blue', 8, 'chase', 'hostile', ['undead', 'ethereal'], {'hp': 42, 'hp_max': 42, 'str': 14, 'dex': 14, 'con': 13, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 13, 'armor': 3, 'speed': 115, 'xp_value': 140, 'danger': 8, 'level': 8}),
        _mn('iron_golem', 'Iron Warden', 'G', 'white', 9, 'wander', 'hostile', ['construct'], {'hp': 70, 'hp_max': 70, 'str': 20, 'dex': 7, 'con': 14, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 14, 'armor': 6, 'speed': 75, 'xp_value': 165, 'danger': 9, 'level': 9}),
        _mn('flame_drake', 'Cinder Drake', 'D', 'red', 10, 'ranged_kite', 'hostile', ['dragon', 'fire', 'ranged'], {'hp': 68, 'hp_max': 68, 'str': 19, 'dex': 13, 'con': 15, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 15, 'armor': 5, 'speed': 110, 'xp_value': 200, 'danger': 10, 'level': 10}),
        _mn('bone_knight', 'Hollow Knight', 'K', 'white', 11, 'chase', 'hostile', ['undead', 'elite'], {'hp': 80, 'hp_max': 80, 'str': 21, 'dex': 12, 'con': 16, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 16, 'armor': 6, 'speed': 100, 'xp_value': 240, 'danger': 11, 'level': 11}),
        _mn('void_stalker', 'Rift Stalker', 'V', 'magenta', 13, 'pack', 'hostile', ['demon', 'pack', 'shadow', 'bleed'], {'hp': 95, 'hp_max': 95, 'str': 23, 'dex': 17, 'con': 18, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 19, 'armor': 5, 'speed': 125, 'xp_value': 320, 'danger': 13, 'level': 13}),
        _mn('ashen_wyrm', 'Ashen Wyrm', 'D', 'magenta', 15, 'chase', 'hostile', ['dragon', 'boss', 'fire'], {'hp': 140, 'hp_max': 140, 'str': 28, 'dex': 14, 'con': 20, 'int': 6, 'wil': 6, 'cha': 4, 'atk': 23, 'armor': 7, 'speed': 105, 'xp_value': 500, 'danger': 15, 'level': 15}),
    ]

def define() -> dict:
    """Static world definition for The Old Law."""
    return {
        "stats": _make_stats(),
        "life_stat": 'hp',
        "terrain": _make_terrain(),
        "damage_kinds": ['physical', 'fire', 'cold', 'lightning', 'poison', 'arcane', 'holy'],
        "statuses": [{'id': 'poisoned', 'name': 'Poisoned', 'max_turns': 50, 'tags': ['harmful']}, {'id': 'bleeding', 'name': 'Bleeding', 'max_turns': 20, 'tags': ['harmful']}, {'id': 'burning', 'name': 'Burning', 'max_turns': 15, 'tags': ['harmful', 'fire']}, {'id': 'stunned', 'name': 'Stunned', 'max_turns': 5, 'tags': ['harmful', 'cc']}, {'id': 'blessed', 'name': 'Blessed', 'max_turns': 60, 'tags': ['beneficial']}, {'id': 'cursed', 'name': 'Cursed', 'max_turns': 60, 'tags': ['harmful']}, {'id': 'hasted', 'name': 'Hasted', 'max_turns': 40, 'tags': ['beneficial']}, {'id': 'lucky', 'name': 'Lucky', 'max_turns': 200, 'tags': ['beneficial']}, {'id': 'weakened', 'name': 'Weakened', 'max_turns': 30, 'tags': ['harmful']}],
        "slots": ['head', 'body', 'main_hand', 'off_hand', 'ring_l', 'ring_r', 'neck', 'feet', 'ranged', 'missile'],
        "races": [{'id': 'human', 'name': 'Human', 'desc': 'Adaptable wanderers of the old roads.', 'stat_mods': {'str': 1, 'dex': 1, 'con': 1, 'int': 1, 'wil': 1, 'cha': 1}, 'traits': ['adaptable']}, {'id': 'dwarf', 'name': 'Dwarf', 'desc': 'Stout delvers forged by stone and fire.', 'stat_mods': {'str': 2, 'dex': -1, 'con': 3, 'wil': 1, 'cha': -1}, 'traits': ['sturdy']}, {'id': 'elf', 'name': 'Elf', 'desc': 'Swift eyes beneath fading canopies.', 'stat_mods': {'str': -1, 'dex': 3, 'con': -1, 'int': 2, 'wil': 1}, 'traits': ['swift']}, {'id': 'orc', 'name': 'Orc', 'desc': 'Fierce survivors of ash and iron.', 'stat_mods': {'str': 3, 'con': 2, 'int': -2, 'cha': -1}, 'traits': ['feral']}],
        "classes": [{'id': 'fighter', 'name': 'Fighter', 'desc': 'Steel, grit, and unyielding nerve.', 'stat_mods': {'str': 3, 'con': 2, 'hp_max': 8}, 'starting_kit': ['short_sword', 'wooden_shield', 'leather_armor', 'healing_potion', 'ration', 'lockpick'], 'abilities': ['power_strike', 'second_wind']}, {'id': 'archer', 'name': 'Archer', 'desc': 'Deadly shots and quick footing.', 'stat_mods': {'dex': 4, 'str': 1, 'hp_max': 4}, 'starting_kit': ['dagger', 'short_bow', 'iron_arrow', 'leather_armor', 'healing_potion', 'lockpick'], 'abilities': ['piercing_shot', 'second_wind']}, {'id': 'wizard', 'name': 'Wizard', 'desc': 'Scholar of cinder and raw will.', 'stat_mods': {'int': 4, 'wil': 2, 'pp_max': 12, 'hp_max': 0}, 'starting_kit': ['oak_staff', 'cloth_robe', 'spirit_potion', 'healing_potion', 'scroll_flame', 'lockpick'], 'abilities': ['arcane_bolt', 'cinder_burst']}, {'id': 'priest', 'name': 'Priest', 'desc': 'Keeper of quiet altars and oaths.', 'stat_mods': {'wil': 4, 'cha': 2, 'pp_max': 8, 'hp_max': 4}, 'starting_kit': ['mace', 'wooden_shield', 'cloth_robe', 'bless_potion', 'healing_potion', 'lockpick'], 'abilities': ['mend_wounds', 'smite']}],
        "abilities": [{'id': 'power_strike', 'name': 'Power Strike', 'cost': {'stat': 'pp', 'amount': 3}, 'targeting': 'adjacent', 'range': 1, 'radius': 0}, {'id': 'second_wind', 'name': 'Second Wind', 'cost': {'stat': 'pp', 'amount': 4}, 'targeting': 'self', 'range': 0, 'radius': 0}, {'id': 'piercing_shot', 'name': 'Piercing Shot', 'cost': {'stat': 'pp', 'amount': 4}, 'targeting': 'ray', 'range': 7, 'radius': 0}, {'id': 'arcane_bolt', 'name': 'Arcane Bolt', 'cost': {'stat': 'pp', 'amount': 4}, 'targeting': 'any_visible', 'range': 7, 'radius': 0}, {'id': 'cinder_burst', 'name': 'Cinder Burst', 'cost': {'stat': 'pp', 'amount': 7}, 'targeting': 'ball', 'range': 6, 'radius': 1}, {'id': 'mend_wounds', 'name': 'Mend Wounds', 'cost': {'stat': 'pp', 'amount': 5}, 'targeting': 'self', 'range': 0, 'radius': 0}, {'id': 'smite', 'name': 'Radiant Smite', 'cost': {'stat': 'pp', 'amount': 5}, 'targeting': 'any_visible', 'range': 5, 'radius': 0}, {'id': 'first_aid', 'name': 'First Aid', 'cost': {'stat': 'pp', 'amount': 5}, 'targeting': 'self', 'range': 0, 'radius': 0}],
        "skills": stock_skills(),
        "item_categories": ['weapon', 'missile', 'armor', 'shield', 'ring', 'amulet', 'potion', 'scroll', 'food', 'drink', 'tool', 'treasure'],
        "item_templates": _make_items(),
        "books": {
            "ability": {"name": "Manual of {}", "value": 650, "reading": 3},
            "scripture": {
                "name": "Scripture of {}", "value": 400, "reading": 3, "favor": 20, "rival": -10,
            },
            "rare": {
                "name": "{author}'s Secrets of {}", "value": 2500, "reading": 5, "raise": 2,
            },
        },
        "monster_templates": _make_monsters(),
        "xp_table": list(_XP_TABLE),
        TRICKS_KEY: list(STOCK_TRICKS),
        "piety": {'min': -100, 'max': 100, 'prayer_timeout': 500},
    }
# fmt: on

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
        "luck": float(USUAL_LUCK),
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
    class_skills = {
        "fighter": {"melee": 2, "endurance": 1},
        "archer": {"small_guns": 2, "perception": 1},
        "wizard": {"lore": 2, "perception": 1},
        "priest": {"first_aid": 2, "persuasion": 1},
    }
    race_bonus = {
        "human": "persuasion", "dwarf": "endurance", "elf": "perception", "orc": "melee"
    }
    skills = dict(class_skills.get(cls["id"], {}))
    if cls["id"] in ("wizard", "priest"):
        skills["reading"] = 2
    if cls["id"] == "wizard":
        skills["appraisal"] = 1
    rb = race_bonus.get(race["id"])
    if rb:
        skills[rb] = int(skills.get(rb, 0)) + 1
    return {
        "stats": stats,
        "inventory": list(cls.get("starting_kit", ())),
        "state": {"race": race["id"], "class": cls["id"], "kills": 0, "combo": 0, "skills": skills},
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
    cha_b = 0.0
    luck_b = 0.0
    for slot, item in e.equipment.items():
        st = item.get("stats", {})
        armor += float(st.get("armor", 0.0))
        str_b += float(st.get("str_bonus", 0.0))
        dex_b += float(st.get("dex_bonus", 0.0))
        con_b += float(st.get("con_bonus", 0.0))
        int_b += float(st.get("int_bonus", 0.0))
        wil_b += float(st.get("wil_bonus", 0.0))
        cha_b += float(st.get("cha_bonus", 0.0))
        luck_b += float(st.get("luck_bonus", 0.0))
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
        "cha_b": cha_b,
        "luck_b": luck_b,
    }


# Hitting someone with a bow or a rifle is clumsy, and so is shooting at arm's length.
BLESSED_ARMOR = 5.0
BLESSED_TO_HIT = 2.0
_BUTT_TO_HIT = -2.0
_POINT_BLANK_TO_HIT = -4.0
# What a rank adds to hit rolls with the weapons that the skill is for.
_MELEE_HIT = 0.6
_GUNS_HIT = 0.8


def _butt(e: Snapshot) -> dict | None:
    """Return the ranged weapon that has to serve as a club, if nothing better is in hand."""
    return None if "main_hand" in e.equipment else e.equipment.get("ranged")


def _base_damage(e: Snapshot, gear: dict[str, float]) -> tuple[float, float]:
    """Return melee damage before strength and skill: the weapon's, or that of bare hands.

    A ranged weapon used as a club adds a little for its weight.
    """
    if gear["dmg_max"] > 0:
        return gear["dmg_min"], gear["dmg_max"]
    club = _butt(e)
    heavy = club is not None and "heavy" in club.get("tags", ())
    lo = max(1.0, e.stat("atk", 2.0) * 0.7) + (1 if heavy else 0)
    hi = max(2.0, e.stat("atk", 3.0) * 1.2) + (2 if heavy else 1 if club else 0)
    return lo, hi


def _divine(e: Snapshot | None) -> dict:
    """Return active divine modifier dict mirrored onto ``e.state['divine']``, or ``{}``."""
    if e is None:
        return {}
    raw = e.state.get("divine")
    return raw if isinstance(raw, dict) else {}


def _luck(
    ctx: Ctx, who: Snapshot, data: dict | None, kind: str, value: int, low: int, high: int, **how
) -> tuple[int, str, list[dict]]:
    """Maybe let luck bend a roll of ``who``: the new number, its math, and the messages."""
    luck = who.stat("luck", 0.0)
    if luck <= 0:
        return value, "", []
    luck += _gear_bonuses(who)["luck_b"] + LUCKY_BONUS * who.has_status("lucky")
    tricks = (data or {}).get(TRICKS_KEY) or STOCK_TRICKS
    bent = bend_roll(ctx.rng, luck, tricks, kind, value, low, high, who.name, **how)
    return bent.value, bent.note, [ops.message(bent.text, "important")] if bent.text else []


def _lucky_d20(
    ctx: Ctx, data: dict | None, roll: int, hits: Callable[[int], bool]
) -> tuple[int, str, list[dict]]:
    """Let the luck of the attacker, or else of the target, bend an attack roll."""
    new, note, told = _luck(ctx, ctx.actor, data, "attack", roll, 1, 20, wins=hits)
    if told or not hits(roll):
        return new, note, told
    return _luck(
        ctx, ctx.target, data, "dodge", roll, 1, 20,
        wins=lambda r: not hits(r), low_is_good=True,
    )


def _bent_expr(expr: str, roll: int, note: str) -> str:
    """Show the number that counts in the math of a roll, and after it what luck did."""
    return re.sub(r"^d20 \d+", f"d20 {roll}", expr) + note if note else expr


def _divine_hit_note(div: dict) -> str:
    """Compact signed note explaining divine ``to_hit`` contribution."""
    parts: list[str] = []
    f_hit = float(div.get("favor_to_hit", 0.0) or 0.0)
    w_hit = float(div.get("wrath_to_hit", 0.0) or 0.0)
    if f_hit:
        parts.append(f"{f_hit:+g} {div.get('favor_short', 'god')}")
    if w_hit:
        parts.append(f"{w_hit:+g} {div.get('wrath_short', 'god')}")
    return " ".join(parts)


def _roll_divine_d20(rng: Rng, div: dict) -> tuple[int, str, bool]:
    """Roll a d20 applying divine advantage, disadvantage, fumble ward, and wrath risk."""
    adv_pct = int(div.get("adv_pct", 0) or 0)
    dis_pct = int(div.get("disadv_pct", 0) or 0)
    f_short = str(div.get("favor_short", "god"))
    f_tier = str(div.get("favor_tier", "Favored"))
    w_short = str(div.get("wrath_short", "god"))
    w_tier = str(div.get("wrath_tier", "Wrath"))

    adv_hit = adv_pct > 0 and rng.roll(1, 100) <= adv_pct
    dis_hit = dis_pct > 0 and rng.roll(1, 100) <= dis_pct
    if adv_hit and dis_hit:
        roll = rng.roll(1, 20)
        expr = f"d20 {roll} [{f_short} vs {w_short} cancel]"
    elif adv_hit:
        r1, r2 = rng.roll(1, 20), rng.roll(1, 20)
        roll = max(r1, r2)
        expr = f"2d20({r1},{r2}->{roll} {f_short}:{f_tier})"
    elif dis_hit:
        r1, r2 = rng.roll(1, 20), rng.roll(1, 20)
        roll = min(r1, r2)
        expr = f"2d20({r1},{r2}->{roll} {w_short}:{w_tier})"
    else:
        roll = rng.roll(1, 20)
        expr = f"d20 {roll}"

    if roll == 1 and div.get("fumble_ward"):
        saved = rng.roll(1, 20)
        expr += f" [1->{saved} warded:{f_short}]"
        roll = saved

    wrath_fumble = roll == 1 and bool(div.get("wrath_on_fumble"))
    return roll, expr, wrath_fumble


def _wrath_fumble_ops(actor: Snapshot, rng: Rng, div: dict) -> list[dict]:
    """Trigger angry-deity punishment on a natural 1 when ``wrath_on_fumble`` is active."""
    w_god = str(div.get("wrath_god", "An angry god"))
    w_short = str(div.get("wrath_short", "god"))
    lvl_bonus = int(actor.stat("level", 1)) // 2
    dmg = rng.roll(1, 4) + lvl_bonus
    math = f"Wrath fumble ({w_short}:Anathema): 1d4+{lvl_bonus}={dmg} + cursed 4t"
    return [
        ops.message(f"{w_god} punishes {actor.name}'s blunder!", "important"),
        ops.damage(actor.id, dmg, "holy", None, math),
        ops.add_status(actor.id, "cursed", 4),
    ]


def derive(e: Snapshot) -> dict:
    """Compute pure derived combat numbers for ``e``."""
    gear = _gear_bonuses(e)
    eff = skill_ranks(e.state, equipment=e.equipment)
    div = _divine(e)
    eff_str = e.stat("str", 10) + gear["str_b"]
    eff_dex = e.stat("dex", 10) + gear["dex_b"]
    eff_con = e.stat("con", 10) + gear["con_b"]
    eff_int = e.stat("int", 10) + gear["int_b"]
    eff_wil = e.stat("wil", 10) + gear["wil_b"]

    base_armor = e.stat("armor", 0) + gear["armor"] + eff["endurance"] * 0.5
    if e.has_status("blessed"):
        base_armor += BLESSED_ARMOR
    if e.has_status("cursed"):
        base_armor = max(0.0, base_armor - 2.0)
    base_armor = max(0.0, base_armor + float(div.get("armor", 0.0) or 0.0))
    base_armor += pinnacle(e.state, "armor")

    to_hit = (
        eff_dex * 0.8
        + e.stat("level", 1)
        + gear["to_hit"]
        + eff["perception"] * 0.4
        + eff["melee"] * _MELEE_HIT
        + float(div.get("to_hit", 0.0) or 0.0)
        + pinnacle(e.state, "to_hit")
    )
    if e.has_status("blessed"):
        to_hit += BLESSED_TO_HIT
    if e.has_status("weakened"):
        to_hit -= 2.0

    defense = (
        eff_dex * 0.6
        + base_armor * 1.4
        + eff["stealth"] * 0.8
        + float(div.get("defense", 0.0) or 0.0)
        + pinnacle(e.state, "defense")
    )
    atk_bonus = max(0.0, (eff_str - 8.0) * 0.5)
    dmg_lo, dmg_hi = _base_damage(e, gear)
    more_dmg = int(div.get("dmg", 0) or 0) + pinnacle(e.state, "dmg")
    crit_shift = int(div.get("crit_shift", 0) or 0) + pinnacle(e.state, "crit")

    return {
        "to_hit": round(to_hit, 2),
        "defense": round(defense, 2),
        "armor": round(base_armor, 2),
        "dmg_min": max(1, int(dmg_lo + atk_bonus * 0.5) + eff["melee"] // 2 + more_dmg),
        "dmg_max": max(2, int(dmg_hi + atk_bonus) + eff["melee"] + more_dmg),
        "spell_power": round(
            eff_int * 0.8
            + eff_wil * 0.5
            + e.stat("level", 1)
            + eff["lore"] * 1.2
            + float(div.get("spell_power", 0.0) or 0.0)
            + pinnacle(e.state, "spell_power"),
            2,
        ),
        "eff_con": eff_con,
        "speed": speed(e),
        "crit_threshold": max(12, crit_threshold(eff["stealth"]) - crit_shift),
        "fov_bonus": eff["perception"] // 3,
    }


def speed(e: Snapshot) -> int:
    """Compute energy gained per scheduler tick (100 = normal)."""
    base = int(e.stat("speed", 100.0))
    if base <= 0:
        base = 100
    gear = _gear_bonuses(e)
    if "player" in e.tags:
        base += int((e.stat("dex", 10.0) + gear["dex_b"] - 10.0) * 2.0)
    if "player" in e.tags or e.state.get("skills"):
        base += skill_ranks(e.state, equipment=e.equipment)["athletics"] * 3
    base += int(_divine(e).get("speed", 0) or 0) + pinnacle(e.state, "speed")
    if e.has_status("hasted"):
        base = int(base * 1.4)
    if e.has_status("stunned"):
        base = int(base * 0.4)
    return int(clamp(base, 40, 260))


def _hit_math(
    roll: int,
    to_hit: float,
    needed: float,
    *,
    roll_expr: str | None = None,
    actor_div: dict | None = None,
    target_div: dict | None = None,
    handicap: str = "",
) -> str:
    """Spell out an attack roll (including divine modifiers) for the log."""
    r_txt = roll_expr or f"d20 {roll}"
    hit_note = " ".join(filter(None, (_divine_hit_note(actor_div or {}), handicap)))
    hit_tag = f" [{hit_note}]" if hit_note else ""
    t_def = float(target_div.get("defense", 0.0) or 0.0) if target_div else 0.0
    t_arm = float(target_div.get("armor", 0.0) or 0.0) if target_div else 0.0
    t_note = ""
    if t_def or t_arm:
        t_short = str(
            (target_div or {}).get("favor_short")
            if (t_def + t_arm) >= 0
            else (target_div or {}).get("wrath_short", "god")
        )
        t_note = f" ({t_short} ward)"
    text = f"{r_txt}{to_hit:+.1f}{hit_tag}={roll + to_hit:.1f} vs {needed:.1f}{t_note}"
    if roll in (1, 20):
        text += f" (a {roll} always {'hits' if roll == 20 else 'misses'})"
    return text


def _damage_range(e: Snapshot, derived: dict) -> str:
    """Spell out where a melee damage range comes from: the weapon, then strength and skill."""
    lo, hi = (int(v) for v in _base_damage(e, _gear_bonuses(e)))
    more_lo, more_hi = derived["dmg_min"] - lo, derived["dmg_max"] - hi
    bonus = f"+{more_lo}" if more_lo == more_hi else f"+{more_lo}..{more_hi}"
    return f"{lo}-{hi} {bonus}"


def _roll_block(ctx: Ctx, data: dict | None, armor: float) -> tuple[int, str, list[dict]]:
    """Roll what armor takes off a blow: half its average is certain, the rest is dice.

    The average is ``armor`` rounded up, which is what armor blocked before it had dice.
    """
    average = int(-(-armor // 1))
    if average <= 0:
        return average, " no armor" if average == 0 else f" +{-average} bad armor", []
    sure = average // 2
    dice = 2 * (average - sure)
    blocked = ctx.rng.randint(0, dice) + sure
    blocked, note, told = _luck(ctx, ctx.target, data, "armor", blocked, sure, sure + dice)
    return blocked, f" -{blocked} armor (0-{dice}{f' +{sure}' if sure else ''}){note}", told


def _after_armor(raw: int, blocked: int) -> tuple[int, str]:
    """Return the damage that gets through, at least 1, and its math."""
    left = raw - blocked
    return max(1, left), f" ={max(1, left)}{' (minimum)' if left < 1 else ''}"


# Monster tag: (status, chance per hit in percent, turns)
_AFFLICTIONS = {"poison": ("poisoned", 30, 8), "bleed": ("bleeding", 30, 5)}


def _ailment(status: str, data: dict) -> str:
    """Return what a condition is called in this world."""
    found = _find_by_id(data["statuses"], status)
    name = str(found["name"]) if found else status
    return {"Poisoned": "poison", "Bleeding": "bleeding"}.get(name, name)


def _afflict(ctx: Ctx, data: dict) -> list[dict]:
    """Let a venomous or slashing attacker that just hit poison its target or make it bleed."""
    actor, target = ctx.actor, ctx.target
    # Monsters in older saves lack newer tags, but their template has them.
    template = _find_by_id(data["monster_templates"], actor.template_id) or {}
    tags = {*actor.tags, *template.get("tags", ())}
    target_div = _divine(target)
    ward_pct = int(target_div.get("ailment_ward_pct", 0) or 0)
    f_god = str(target_div.get("favor_god", "A god"))
    f_short = str(target_div.get("favor_short", "god"))
    out: list[dict] = []
    for tag, (status, chance, turns) in _AFFLICTIONS.items():
        # No second dose while the first one works, so a pack can't stretch it forever.
        if tag not in tags or target.has_status(status) or ctx.rng.roll(1, 100) > chance:
            continue
        if ward_pct > 0:
            ward_roll = ctx.rng.roll(1, 100)
            if ward_roll <= ward_pct:
                out.append(
                    ops.message(f"{f_god} wards {target.name} from {_ailment(status, data)}!")
                )
                out.append(
                    ops.message(
                        f"Ailment ward ({f_short}): d100 {ward_roll}<={ward_pct}% -> resisted",
                        "math",
                    )
                )
                continue
        dmg = 1 if actor.stat("level", 1) < 6 else 2
        out.append(ops.add_status(target.id, status, turns, {"dmg": dmg}))
        text = f"{target.name} now suffers from {_ailment(status, data)}!"
        out.append(ops.message(text, "important"))
    return out


def melee(ctx: Ctx, data: dict | None = None) -> list[dict]:
    """Resolve a melee strike from ``ctx.actor`` against ``ctx.target``."""
    actor = ctx.actor
    target = ctx.target
    if actor is None or target is None:
        return []
    a_div = _divine(actor)
    t_div = _divine(target)
    ad = derive(actor)
    td = derive(target)
    club = _butt(actor)
    to_hit = ad["to_hit"] + (_BUTT_TO_HIT if club else 0.0)
    roll, roll_expr, wrath_fumble = _roll_divine_d20(ctx.rng, a_div)
    hit_threshold = td["defense"] - to_hit + 6.0

    def hits(r: int) -> bool:
        return r != 1 and (r >= 20 or r >= hit_threshold)

    roll, luck_note, luck_ops = _lucky_d20(ctx, data, roll, hits)
    roll_expr = _bent_expr(roll_expr, roll, luck_note)
    wrath_fumble = wrath_fumble and not luck_ops
    hit_math = _hit_math(
        roll,
        to_hit,
        td["defense"] + 6.0,
        roll_expr=roll_expr,
        actor_div=a_div,
        target_div=t_div,
        handicap=f"{_BUTT_TO_HIT:+g} clubbing" if club else "",
    )
    if not hits(roll):
        miss_ops = [
            *luck_ops,
            ops.message(f"{actor.name} misses {target.name}."),
            ops.message(hit_math, "math"),
        ]
        if wrath_fumble:
            miss_ops.extend(_wrath_fumble_ops(actor, ctx.rng, a_div))
        return miss_ops
    top = max(ad["dmg_min"], ad["dmg_max"])
    raw = ctx.rng.randint(ad["dmg_min"], top)
    raw, luck_note, told = _luck(
        ctx, actor, data, "damage", raw, ad["dmg_min"], top, limit=top * 2
    )
    luck_ops += told
    crit_thr = int(ad.get("crit_threshold", 20))
    is_crit = roll >= crit_thr
    div_dmg = int(a_div.get("dmg", 0) or 0)
    dmg_note = f" [{div_dmg:+d} {a_div.get('favor_short', 'god')}]" if div_dmg else ""
    math = f"{hit_math} | {raw} dmg ({_damage_range(actor, ad)}){luck_note}{dmg_note}"
    if is_crit:
        raw = int(raw * 1.5) + 1
        crit_note = (
            f" ({crit_thr}+ {a_div.get('favor_short', 'god')})"
            if int(a_div.get("crit_shift", 0) or 0) > 0
            else ""
        )
        math += f" x1.5+1 crit{crit_note} ={raw}"
    blocked, block_math, told = _roll_block(ctx, data, td["armor"] * 0.4)
    luck_ops += told
    if float(t_div.get("armor", 0.0) or 0.0):
        t_lbl = (
            t_div.get("favor_short", "god")
            if float(t_div.get("armor", 0.0)) > 0
            else t_div.get("wrath_short", "god")
        )
        block_math += f" [{float(t_div['armor']):+g} {t_lbl}]"
    mitigated, left_math = _after_armor(raw, blocked)
    math += block_math + left_math
    if is_crit:
        msg = f"{actor.name} lands a critical blow on {target.name} for {mitigated}!"
    else:
        msg = f"{actor.name} hits {target.name} for {mitigated}."
    if club:
        msg = f"{msg[:-1]}, clubbing with the {club['name']}{msg[-1]}"
    return [
        *luck_ops,
        ops.message(msg),
        ops.damage(target.id, mitigated, "physical", actor.id, math),
        *(_afflict(ctx, data or define()) if mitigated < target.stat("hp") else []),
    ]


def _adjacent(a: Snapshot, b: Snapshot) -> bool:
    if a.pos is None or b.pos is None or a.pos[0] != b.pos[0]:
        return False
    return max(abs(a.pos[1] - b.pos[1]), abs(a.pos[2] - b.pos[2])) <= 1


def ranged(ctx: Ctx, data: dict | None = None) -> list[dict]:
    """Resolve a ranged attack using ``ctx.weapon`` or ``ctx.item``."""
    actor = ctx.actor
    target = ctx.target
    if actor is None or target is None:
        return []
    a_div = _divine(actor)
    t_div = _divine(target)
    combined = bool(ctx.weapon and ctx.item)
    wpn_st = (ctx.weapon or {}).get("stats", {}) if combined else {}
    proj = ctx.item or ctx.weapon or {}
    pst = proj.get("stats", {})
    ad = derive(actor)
    td = derive(target)
    gear = _gear_bonuses(actor)
    eff = skill_ranks(actor.state, equipment=actor.equipment)
    if combined:
        lo = max(1, int(wpn_st.get("dmg_min", 0)) + int(pst.get("dmg_min", 1)))
        hi = max(lo, int(wpn_st.get("dmg_max", 0)) + int(pst.get("dmg_max", 2)))
        r_hit_bonus = float(wpn_st.get("to_hit", 0.0)) + float(pst.get("to_hit", 0.0))
        rng_src = " wpn+ammo"
    else:
        lo = max(1, int(pst.get("dmg_min", 2)))
        hi = max(lo, int(pst.get("dmg_max", 5)))
        r_hit_bonus = float(pst.get("to_hit", 0.0))
        rng_src = ""
    close = combined and _adjacent(actor, target)
    guns = eff[ranged_skill((ctx.weapon or proj).get("tags", ()))]
    r_hit_bonus += guns * _GUNS_HIT - eff["melee"] * _MELEE_HIT
    total_to_hit = ad["to_hit"] + r_hit_bonus + (_POINT_BLANK_TO_HIT if close else 0.0)
    dex_bonus = max(0, int((actor.stat("dex", 10) + gear["dex_b"] - 8) * 0.35))
    ranged_bonus = guns // 2 + pinnacle(actor.state, "dmg")
    div_dmg = int(a_div.get("dmg", 0) or 0)
    roll, roll_expr, wrath_fumble = _roll_divine_d20(ctx.rng, a_div)
    hit_threshold = td["defense"] - total_to_hit + 7.0

    def hits(r: int) -> bool:
        return r != 1 and (r >= 20 or r >= hit_threshold)

    roll, luck_note, luck_ops = _lucky_d20(ctx, data, roll, hits)
    roll_expr = _bent_expr(roll_expr, roll, luck_note)
    wrath_fumble = wrath_fumble and not luck_ops
    hit_math = _hit_math(
        roll,
        total_to_hit,
        td["defense"] + 7.0,
        roll_expr=roll_expr,
        actor_div=a_div,
        target_div=t_div,
        handicap=f"{_POINT_BLANK_TO_HIT:+g} too close" if close else "",
    )
    if not hits(roll):
        miss_ops = [
            *luck_ops,
            ops.message(f"{actor.name}'s shot misses {target.name}."),
            ops.message(hit_math, "math"),
        ]
        if wrath_fumble:
            miss_ops.extend(_wrath_fumble_ops(actor, ctx.rng, a_div))
        return miss_ops
    rolled = ctx.rng.randint(lo, hi)
    rolled, luck_note, told = _luck(ctx, actor, data, "damage", rolled, lo, hi, limit=hi * 2)
    luck_ops += told
    raw = max(1, rolled + dex_bonus + ranged_bonus + div_dmg)
    blocked, block_math, told = _roll_block(ctx, data, td["armor"] * 0.3)
    luck_ops += told
    if float(t_div.get("armor", 0.0) or 0.0):
        t_lbl = (
            t_div.get("favor_short", "god")
            if float(t_div.get("armor", 0.0)) > 0
            else t_div.get("wrath_short", "god")
        )
        block_math += f" [{float(t_div['armor']):+g} {t_lbl}]"
    dmg, left_math = _after_armor(raw, blocked)
    dmg_note = f" [{div_dmg:+d} {a_div.get('favor_short', 'god')}]" if div_dmg else ""
    math = (
        f"{hit_math} | {rolled} dmg ({lo}-{hi}{rng_src}){luck_note}"
        f" +{dex_bonus + ranged_bonus}{dmg_note}"
    )
    math += block_math + left_math
    crit_thr = int(ad.get("crit_threshold", 20))
    is_crit = roll >= crit_thr
    if is_crit:
        dmg = int(dmg * 1.5) + 1
        crit_note = (
            f" ({crit_thr}+ {a_div.get('favor_short', 'god')})"
            if int(a_div.get("crit_shift", 0) or 0) > 0
            else ""
        )
        math += f" x1.5+1 crit{crit_note} ={dmg}"
        msg = f"{actor.name} lands a critical shot on {target.name} for {dmg}!"
    else:
        msg = f"{actor.name} strikes {target.name} from afar for {dmg}."
    return [
        *luck_ops,
        ops.message(msg),
        ops.damage(target.id, dmg, "physical", actor.id, math),
    ]


def _aim_ability(
    ctx: Ctx, data: dict, actor: Snapshot, target: Snapshot, out: list[dict]
) -> tuple[bool, float, str]:
    """Roll the aim of a ranged ability: whether it hits, its damage factor, and the math.

    It misses `SPELL_MISS_SHARE` times less often than a ranged weapon would, with Perception
    in place of the weapon skill.
    """
    eff = skill_ranks(actor.state, equipment=actor.equipment)
    aim, ad = eff["perception"], derive(actor)
    to_hit = ad["to_hit"] - eff["melee"] * _MELEE_HIT + aim * _GUNS_HIT
    needed = derive(target)["defense"] + 7.0 - to_hit
    failing_rolls = clamp(maths.ceil(needed) - 1, 1, 19)
    miss = max(1, round(failing_rolls * 5 / SPELL_MISS_SHARE))
    crit = (21 - int(ad["crit_threshold"])) * 5 + aim * SPELL_CRIT_PCT_PER_RANK
    roll = ctx.rng.roll(1, 100)
    roll, luck_note, told = _luck(
        ctx, actor, data, "attack", roll, 1, 100, wins=lambda r: r > miss
    )
    if not told and roll > miss:
        roll, luck_note, told = _luck(
            ctx, target, data, "dodge", roll, 1, 100,
            wins=lambda r: r <= miss, low_is_good=True,
        )
    out += told
    note = f"d100 {roll}{luck_note} (miss 1-{miss}, crit {101 - crit}+)"
    if roll <= miss:
        return False, 0.0, note
    factor = spell_crit_factor(aim, int(actor.stat("level", 1))) if roll > 100 - crit else 1.0
    return True, factor, note


def _ability_damage(dmg: int, factor: float) -> tuple[int, str]:
    if factor == 1.0:
        return dmg, f"={dmg}, no armor"
    more = int(dmg * factor)
    return more, f"={dmg} x{factor:.2f} crit ={more}, no armor"


def _crit_tag(factor: float) -> str:
    return ", a critical hit!" if factor > 1.0 else "!"


def ability(ctx: Ctx, data: dict | None = None) -> list[dict]:
    """Resolve an active class ability, worded with the names in ``data`` (default: stock)."""
    actor = ctx.actor
    aid = ctx.ability_id
    if actor is None or not aid:
        return []
    data = data or define()
    adef = _find_by_id(data["abilities"], aid)
    if adef is None:
        return [ops.message("Unknown ability.")]
    gear = _gear_bonuses(actor)
    eff = skill_ranks(actor.state, equipment=actor.equipment)
    div = _divine(actor)
    heal_pct = int(div.get("heal_pct", 0) or 0)
    sp_div = float(div.get("spell_power", 0.0) or 0.0)
    sp_note = f" [{sp_div:+g} {div.get('favor_short', 'god')}]" if sp_div else ""
    label = adef["name"]
    cost_stat = str(adef["cost"]["stat"])
    cost_amt = float(ability_cost(adef, actor.state, equipment=actor.equipment))
    if actor.stat(cost_stat, 0.0) < cost_amt:
        return [ops.message(f"Not enough {cost_stat.upper()} for {label}.")]

    out: list[dict] = [ops.mod_stat(actor.id, cost_stat, -cost_amt)]
    sp = derive(actor)["spell_power"]
    targets = ctx.targets or ((ctx.target,) if ctx.target is not None else ())

    if aid == "power_strike":
        if not targets:
            return [ops.message("No target adjacent.")]
        t = targets[0]
        ad = derive(actor)
        rolled = ctx.rng.randint(ad["dmg_min"], ad["dmg_max"])
        dmg = int(rolled * 1.6) + 2
        div_dmg = int(div.get("dmg", 0) or 0)
        d_note = f" [{div_dmg:+d} {div.get('favor_short', 'god')}]" if div_dmg else ""
        math = f"always hits | {rolled} dmg ({_damage_range(actor, ad)}){d_note} x1.6+2 ={dmg}, no armor"
        out.append(ops.message(f"{actor.name} uses {label} on {t.name} for {dmg}!"))
        out.append(ops.damage(t.id, max(1, dmg), "physical", actor.id, math))
    elif aid == "second_wind":
        base_heal = int(8 + (actor.stat("con", 10) + gear["con_b"]) * 0.6)
        heal_amt = int(round(base_heal * (1.0 + eff["first_aid"] * 0.10 + heal_pct / 100.0)))
        out.append(ops.heal(actor.id, heal_amt, "hp"))
        out.append(ops.message(f"{actor.name} uses {label} (+{heal_amt} HP)."))
        h_note = f" +{heal_pct}%({div.get('favor_short', 'god')})" if heal_pct else ""
        out.append(ops.message(f"{label}: base {base_heal}{h_note} = +{heal_amt} HP", "math"))
    elif aid == "piercing_shot":
        if not targets:
            return [ops.message("No target in sight.")]
        t = targets[0]
        hit, factor, aim = _aim_ability(ctx, data, actor, t, out)
        if not hit:
            out.append(ops.message(f"{actor.name}'s {label} misses {t.name}."))
            return [*out, ops.message(aim, "math")]
        base = 4 + (actor.stat("dex", 10) + gear["dex_b"]) * 0.4 + actor.stat("level", 1) * 0.3
        rolled = ctx.rng.randint(0, 4)
        dmg, total = _ability_damage(max(2, int(base + rolled)), factor)
        math = f"{aim} | {rolled} dmg (0-4) +{base:.1f} {total}"
        out.append(ops.message(f"{actor.name}'s {label} hits {t.name} for {dmg}{_crit_tag(factor)}"))
        out.append(ops.damage(t.id, dmg, "physical", actor.id, math))
    elif aid == "arcane_bolt":
        if not targets:
            return [ops.message("No target in sight.")]
        t = targets[0]
        hit, factor, aim = _aim_ability(ctx, data, actor, t, out)
        if not hit:
            out.append(ops.message(f"{actor.name}'s {label} misses {t.name}."))
            return [*out, ops.message(aim, "math")]
        base = 8 + sp * 0.3
        rolled = ctx.rng.randint(1, 5)
        dmg, total = _ability_damage(max(3, int(base + rolled)), factor)
        math = f"{aim} | {rolled} dmg (1-5) +{base:.1f} spl{sp_note} {total}"
        out.append(ops.message(f"{actor.name}'s {label} sears {t.name} for {dmg}{_crit_tag(factor)}"))
        out.append(ops.damage(t.id, dmg, "arcane", actor.id, math))
    elif aid == "cinder_burst":
        base = 5 + sp * 0.3
        out.append(ops.message(f"{actor.name} unleashes {label}!"))
        for t in targets:
            hit, factor, aim = _aim_ability(ctx, data, actor, t, out)
            if not hit:
                out.append(ops.message(f"{label} misses {t.name}."))
                out.append(ops.message(aim, "math"))
                continue
            rolled = ctx.rng.randint(1, 6)
            dmg, total = _ability_damage(max(3, int(base + rolled)), factor)
            if factor > 1.0:
                out.append(ops.message(f"{label} hits {t.name} for {dmg}{_crit_tag(factor)}"))
            math = f"{t.name}: {aim} | {rolled} dmg (1-6) +{base:.1f} spl{sp_note} {total}"
            out.append(ops.damage(t.id, dmg, "fire", actor.id, math))
            out.append(ops.add_status(t.id, "burning", 3, {"dmg": 2}))
    elif aid == "mend_wounds":
        base_heal = int(10 + (actor.stat("wil", 10) + gear["wil_b"]) * 0.8)
        heal_amt = int(round(base_heal * (1.0 + eff["first_aid"] * 0.10 + heal_pct / 100.0)))
        out.append(ops.heal(actor.id, heal_amt, "hp"))
        out.append(ops.remove_status(actor.id, "bleeding"))
        out.append(ops.message(f"{actor.name} uses {label} (+{heal_amt} HP)."))
        h_note = f" +{heal_pct}%({div.get('favor_short', 'god')})" if heal_pct else ""
        out.append(ops.message(f"{label}: base {base_heal}{h_note} = +{heal_amt} HP", "math"))
    elif aid == "first_aid":
        rank = eff["first_aid"]
        chance = first_aid_chance(rank, actor.stat("int", 10) + gear["int_b"])
        roll = ctx.rng.roll(1, 100)
        roll, luck_note, told = _luck(
            ctx, actor, data, "heal", roll, 1, 100,
            wins=lambda r: r <= chance, low_is_good=True,
        )
        out += told
        math = f"{label}: d100 {roll}{'<=' if roll <= chance else '>'}{chance}%{luck_note}"
        if roll > chance:
            out.append(ops.message(f"{actor.name} fumbles with the bandages. {label} fails."))
            out.append(ops.message(math, "math"))
        else:
            rolled = ctx.rng.roll(1, 8)
            base = 4 + 3 * rank + int(actor.stat("level", 1))
            heal_amt = int(round((rolled + base) * (1.0 + heal_pct / 100.0)))
            out.append(ops.heal(actor.id, heal_amt, "hp"))
            out.append(ops.remove_status(actor.id, "bleeding"))
            out.append(ops.message(f"{actor.name} uses {label} (+{heal_amt} HP)."))
            h_note = f" +{heal_pct}%({div.get('favor_short', 'god')})" if heal_pct else ""
            out.append(
                ops.message(f"{math} | {rolled} (1-8) +{base}{h_note} = +{heal_amt} HP", "math")
            )
    elif aid == "smite":
        if not targets:
            return [ops.message("No target in sight.")]
        t = targets[0]
        mult = 1.4 if any(t.has_tag(x) for x in ("undead", "demon", "smite_weak")) else 1.0
        hit, factor, aim = _aim_ability(ctx, data, actor, t, out)
        if not hit:
            out.append(ops.message(f"{actor.name}'s {label} misses {t.name}."))
            return [*out, ops.message(aim, "math")]
        base = 7 + sp * 0.28
        rolled = ctx.rng.randint(1, 5)
        dmg, total = _ability_damage(max(3, int((base + rolled) * mult)), factor)
        weak = f" x{mult:g} weakness" if mult > 1 else ""
        math = f"{aim} | {rolled} dmg (1-5) +{base:.1f} spl{sp_note}{weak} {total}"
        out.append(ops.message(f"{actor.name}'s {label} strikes {t.name} for {dmg}{_crit_tag(factor)}"))
        out.append(ops.damage(t.id, dmg, "holy", actor.id, math))
    return out


def use_item(ctx: Ctx, data: dict | None = None) -> list[dict]:
    """Use a consumable item on ``ctx.actor`` or ``ctx.targets``."""
    actor = ctx.actor
    item = ctx.item
    if actor is None or item is None:
        return []
    st = item.get("stats", {})
    eff = skill_ranks(actor.state, equipment=actor.equipment)
    div = _divine(actor)
    heal_pct = int(div.get("heal_pct", 0) or 0)
    out: list[dict] = []
    if "heal_hp" in st:
        base_hp = int(st["heal_hp"])
        amt = max(1, int(round(base_hp * (1.0 + eff["first_aid"] * 0.10 + heal_pct / 100.0))))
        out.append(ops.heal(actor.id, amt, "hp"))
        out.append(ops.message(f"{actor.name} uses {item['name']} (+{amt} HP)."))
        if heal_pct:
            out.append(
                ops.message(
                    f"Heal roll: base {base_hp} +{heal_pct}%({div.get('favor_short', 'god')}) "
                    f"= +{amt} HP",
                    "math",
                )
            )
    if "heal_pp" in st:
        base_pp = int(st["heal_pp"])
        amt = max(1, int(round(base_pp * (1.0 + eff["first_aid"] * 0.10 + heal_pct / 100.0))))
        out.append(ops.heal(actor.id, amt, "pp"))
        out.append(ops.message(f"{actor.name} uses {item['name']} (+{amt} PP)."))
        if heal_pct:
            out.append(
                ops.message(
                    f"PP roll: base {base_pp} +{heal_pct}%({div.get('favor_short', 'god')}) "
                    f"= +{amt} PP",
                    "math",
                )
            )
    if "cure" in st:
        out.append(ops.remove_status(actor.id, "poisoned"))
        out.append(ops.remove_status(actor.id, "bleeding"))
        out.append(ops.message(f"{actor.name} feels healthier."))
    if "grant_status_hasted" in st:
        out.append(ops.add_status(actor.id, "hasted", int(st["grant_status_hasted"])))
        out.append(ops.message(f"The world slows around {actor.name}!"))
    if "grant_status_blessed" in st:
        turns = int(st["grant_status_blessed"])
        out.append(ops.add_status(actor.id, "blessed", turns))
        out.append(
            ops.message(
                f"{actor.name} feels protected: +{BLESSED_ARMOR:g} armor, "
                f"+{BLESSED_TO_HIT:g} to hit for {turns} turns."
            )
        )
    if "grant_status_lucky" in st:
        turns = int(st["grant_status_lucky"])
        out.append(ops.add_status(actor.id, "lucky", turns))
        text = f"Fate winks at {actor.name}: +{LUCKY_BONUS} Luck for {turns} turns."
        out.append(ops.message(text, "important"))
    if "luck_gain" in st:
        more = int(st["luck_gain"])
        out.append(ops.mod_stat(actor.id, "luck", more))
        text = f"{actor.name} finds a four-leaf clover at the bottom: +{more} Luck for good."
        out.append(ops.message(text, "important"))
    if "gold_amount" in st:
        amt = int(st["gold_amount"])
        out.append(ops.mod_stat(actor.id, "gold", amt))
        money = _find_by_id((data or define())["stats"], "gold")
        out.append(ops.message(f"Found {amt} {money['name'].lower()}."))
    if "reveal_radius" in st and actor.pos is not None:
        out.append(ops.reveal((actor.pos[1], actor.pos[2]), int(st["reveal_radius"])))
        out.append(ops.message(f"{actor.name} learns the layout of the area."))
    if "aoe_dmg" in st:
        dmg = int(st["aoe_dmg"])
        out.append(ops.message(f"{item['name']} erupts in flames!"))
        for t in ctx.targets:
            out.append(ops.damage(t.id, dmg, "fire", actor.id))
    return out


def on_turn(ctx: Ctx, data: dict | None = None) -> list[dict]:
    """Process per-turn regeneration and status damage ticks."""
    actor = ctx.actor
    if actor is None:
        return []
    eff = skill_ranks(actor.state, equipment=actor.equipment)
    dot_red = eff["endurance"] // 3
    out: list[dict] = []
    for status, kind in (("poisoned", "poison"), ("bleeding", "bleed")):
        if not actor.has_status(status):
            continue
        dmg = max(1, int(actor.statuses[status].get("data", {}).get("dmg", 2)) - dot_red)
        name = _ailment(status, data or define())
        out.append(ops.message(f"{actor.name} suffers from {name} (-{dmg})."))
        out.append(ops.damage(actor.id, dmg, kind))
    if actor.has_status("burning"):
        out.append(ops.message(f"Flames lick {actor.name}."))
        out.append(ops.damage(actor.id, max(1, 3 - dot_red), "fire"))
    if "player" in actor.tags:
        hp_iv = max(2, 10 - eff["survival"] // 2)
        pp_iv = max(2, 8 - eff["survival"] // 2)
        if ctx.turn % hp_iv == 0 and actor.stat("hp") < actor.stat("hp_max"):
            out.append(ops.heal(actor.id, 1, "hp"))
        regen = pinnacle(actor.state, "regen")
        if regen and actor.stat("hp") < actor.stat("hp_max"):
            out.append(ops.heal(actor.id, regen, "hp"))
        if ctx.turn % pp_iv == 0 and actor.stat("pp") < actor.stat("pp_max"):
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
        eff = skill_ranks(killer.state, equipment=killer.equipment)
        base_gold = int(victim.stat("danger", 1.0) * ctx.rng.randint(1, 5))
        gold_mult = 1.0 + eff["scavenging"] * 0.10
        gold = max(0, int(round(base_gold * gold_mult)))
        if gold > 0:
            out.append(ops.mod_stat(killer.id, "gold", gold))
    return out


def level_up(ctx: Ctx) -> list[dict]:
    """Increase stats and restore part of vitality on level-up."""
    actor = ctx.actor
    if actor is None:
        return []
    gear = _gear_bonuses(actor)
    eff = skill_ranks(actor.state, equipment=actor.equipment)
    new_lvl = int(actor.stat("level", 1)) + 1
    hp_gain = 4 + int((actor.stat("con", 10) + gear["con_b"]) * 0.25) + eff["endurance"] // 2
    pp_gain = 2 + int((actor.stat("wil", 10) + gear["wil_b"]) * 0.2)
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


def skill_check(ctx: Ctx, data: dict | None = None) -> dict:
    """Resolve a d20 skill check against ``ctx.difficulty`` with skills and divine odds."""
    actor = ctx.actor
    dc = int(ctx.difficulty)
    if actor is None:
        return {"success": False, "margin": -dc, "rank": 0, "math": ""}
    asked = str(ctx.stat_or_skill or "").strip().lower()
    data = data or define()
    skill_id = find_skill(asked)
    if skill_id is not None:
        stat_key = skill_id
        gov = _find_by_id(data["skills"], skill_id)["governing_stat"]
    else:
        named = (s["id"] for s in data["stats"] if asked in (s["id"], s["name"].lower()))
        stat_key = gov = next(named, "wil")
    gear = _gear_bonuses(actor)
    gov_val = actor.stat(gov, 10.0) + gear.get(f"{gov}_b", 0.0)
    mod = int((gov_val - 10.0) * 0.5)
    rank = skill_ranks(actor.state, equipment=actor.equipment).get(stat_key, 0)
    div = _divine(actor)
    div_mod = int(div.get("skill_mod", 0) or 0)
    raw_roll, roll_expr, _ = _roll_divine_d20(ctx.rng, div)
    bonus = mod + rank + div_mod
    raw_roll, luck_note, told = _luck(
        ctx, actor, data, "skill", raw_roll, 1, 20, wins=lambda r: r + bonus >= dc
    )
    roll_expr = _bent_expr(roll_expr, raw_roll, luck_note)
    total = raw_roll + bonus
    margin = total - dc
    div_note = ""
    if div_mod or div.get("favor_god_id") or div.get("wrath_god_id"):
        f_tag = f"{div.get('favor_short', '')}:{div.get('favor_tier', '')}" if div.get("favor_god_id") else ""
        w_tag = f"{div.get('wrath_short', '')}:{div.get('wrath_tier', '')}" if div.get("wrath_god_id") else ""
        lbl = "/".join(x for x in (f_tag, w_tag) if x)
        if div_mod:
            div_note = f" {div_mod:+d}({lbl})"
    rank_note = f" {rank:+d}(rank)" if rank else ""
    outcome = "PASS" if margin >= 0 else "FAIL"
    math = (
        f"Check {stat_key}: {roll_expr} {mod:+d}({gov.upper()}){rank_note}{div_note}"
        f" ={total} vs DC {dc} -> {outcome} ({margin:+d})"
    )
    return {
        "success": margin >= 0,
        "margin": margin,
        "rank": rank,
        "roll": raw_roll,
        "total": total,
        "divine_mod": div_mod,
        "math": math,
        "luck": told[0]["text"] if told else "",
    }


def terrain_enter(ctx: Ctx, data: dict | None = None) -> list[dict]:
    """Handle hazards when stepping onto special terrain."""
    actor = ctx.actor
    tid = ctx.terrain_id
    if actor is None or tid is None:
        return []
    if tid == "lava":
        eff = skill_ranks(actor.state, equipment=actor.equipment)
        dmg = max(1, 6 - eff["endurance"] // 3)
        hazard = _find_by_id((data or define())["terrain"], tid) or {}
        return [
            ops.message(f"{hazard.get('name', 'Lava')} burns {actor.name}!", "important"),
            ops.damage(actor.id, dmg, "fire"),
            ops.add_status(actor.id, "burning", 2, {"dmg": 3}),
        ]
    return []


def price(ctx: Ctx) -> int:
    """Compute item trade price adjusted by actor charisma and bargaining."""
    item = ctx.item or {}
    base = int(item.get("stats", {}).get("value", 10))
    cha = 10.0
    if ctx.actor is not None:
        worn = ctx.actor.equipment.values()
        cha = ctx.actor.stat("cha", 10.0) + sum(
            float(i.get("stats", {}).get("cha_bonus", 0.0)) for i in worn
        )
    bargaining = (
        skill_ranks(ctx.actor.state, equipment=ctx.actor.equipment)["persuasion"]
        if ctx.actor is not None
        else 0
    )
    price_pct = int(_divine(ctx.actor).get("price_pct", 0) or 0)
    if ctx.actor is not None:
        price_pct -= pinnacle(ctx.actor.state, "price_pct")
    factor = clamp(1.15 - (cha - 10.0) * 0.02 - bargaining * 0.04 + price_pct / 100.0, 0.30, 1.75)
    return max(1, int(round(base * factor)))
