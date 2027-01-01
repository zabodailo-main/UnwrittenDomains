"""The rules of play in plain words, for the Game Master's answers. The text is `handbook.md`."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from udom.engine import books, difficulty, luck, needs, recognition, skills, trade
from udom.gm import quests
from udom.gods import pantheon, piety, religion
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.rules.client import RulesInterface

_FILE = Path(__file__).with_name("handbook.md")
_QUESTS = "Quests"
# The page that a question about the current quest needs too.
_QUEST_PAGES = {
    "consecrate": "Altars and favor",
    "sacrifice": "Altars and favor",
    "desecrate": "Altars and favor",
    "supply": "Trade",
    "rescue": "Locks and chests",
    "boss_bounty": "Fighting",
    "hunt": "Fighting",
}


class Page(NamedTuple):
    title: str
    words: re.Pattern[str]
    text: str


@cache
def pages() -> tuple[Page, ...]:
    """Return all pages, with their values not filled in yet."""
    found = []
    for part in _FILE.read_text(encoding="utf-8").split("\n## ")[1:]:
        title, words, text = part.split("\n", 2)
        stems = [re.escape(w.strip()) for w in words.removeprefix("words:").split(",")]
        found.append(Page(title.strip(), re.compile(rf"\b(?:{'|'.join(stems)})"), text.strip()))
    return tuple(found)


def _values(state: GameState, rules: RulesInterface) -> dict[str, Any]:
    from udom.ai.agy_info import model_context_window
    from udom.engine.game import MAX_LOG
    from udom.gm import chat

    rdef = rules.define()
    hero = state.player()
    ranks = skills.skill_ranks(hero.state, equipment=hero.equipment, store=state.entities)
    level = int(hero.stats.get("level", 1))
    scripture = books.book_kind(rdef, "scripture")
    buy, sell = trade.rates(state, rules)
    if hero.state.get("literate", True) or ranks["reading"]:
        reading = f"has rank {ranks['reading']}"
    else:
        reading = "can't read and can't learn it with skill points"
    named = {
        f"skill_{s['id']}": s["name"]
        for s in skills.collect_available_skills(rdef, state.world_concept)
    }
    win_level = len(rdef["xp_table"])
    doom_hits, doom_dealt = difficulty.doom(win_level - 1)
    return {
        **named,
        "convert_gain": pantheon.CONVERT_GAIN,
        "convert_wrath": pantheon.CONVERT_WRATH,
        "desecrate_loss": pantheon.DESECRATE_LOSS,
        "desecrate_rival": pantheon.DESECRATE_RIVAL_GAIN,
        "patron_min": religion.PATRON_MIN_PIETY,
        "patron_gain": pantheon.PATRON_GAIN,
        "patron_left": pantheon.PATRON_LEFT_LOSS,
        "offer_min": religion.OFFER_MIN,
        "offer_max": religion.OFFER_MAX,
        "offer_best": religion.OFFER_BEST,
        "liked": f"{piety.LIKED:+d}",
        "disliked": f"{piety.DISLIKED:+d}",
        "reaction_turns": piety.REACTION_COOLDOWN_TURNS,
        "prayer_rest": piety.PietyTracker(rdef).default_cooldown,
        "prayer_rival": piety.PRAYER_RIVAL_LOSS,
        "max_quests": quests.MAX_OPEN,
        "quest_favor": quests.CONSECRATE_FAVOR,
        "desecrate_favor": quests.DESECRATE_FAVOR,
        "know_base": recognition.BASE_CHANCE,
        "know_rank": recognition.PER_RANK,
        "know_int": recognition.PER_INT,
        "know_now": recognition.chance(state),
        "scroll_rank": skills.SCROLL_RANK,
        "book_rank": skills.BOOK_RANK,
        "rare_rank": skills.RARE_BOOK_RANK,
        "scroll_pct": skills.SCROLL_PCT_PER_RANK,
        "reading_now": reading,
        "scripture_favor": scripture["favor"],
        "scripture_rival": scripture["rival"],
        "rare_raise": books.book_kind(rdef, "rare")["raise"],
        "book_danger": books.BOOK_DANGER,
        "rare_danger": books.RARE_BOOK_DANGER,
        "book_level": books.BOOK_LEVEL,
        "rare_level": books.RARE_BOOK_LEVEL,
        "rare_low": books.RARE_PRICE[0],
        "rare_high": books.RARE_PRICE[1],
        "spell_miss": skills.SPELL_MISS_SHARE,
        "spell_crit": skills.SPELL_CRIT_PCT_PER_RANK,
        "spell_crit_now": f"{skills.spell_crit_factor(ranks['perception'], level):.2f}",
        "energy": stat_name(rdef, "pp"),
        "needs": ", ".join(f"{n.label} lasts {n.lasts} turns" for n in needs.NEEDS),
        "need_low": f"{needs.LOW:.0f}",
        "need_critical": f"{needs.CRITICAL:.0f}",
        "sips": needs.SKIN_SIPS,
        "sip": f"{needs.SIP_VALUE:.0f}",
        "buy_now": buy,
        "sell_now": sell,
        "restock": trade.RESTOCK_TURNS,
        "calm_level": difficulty.LAST_CALM_LEVEL,
        "win_level": win_level,
        "last_level": win_level - 1,
        "doom_hits": f"{doom_hits:.1f}",
        "doom_weaker": f"{1 - doom_dealt:.0%}",
        "doom_least": f"{difficulty.least_hit(win_level - 1):.0%}",
        "stat_points": skills.STAT_POINTS_PER_LEVEL,
        "skill_points": skills.SKILL_POINTS_PER_LEVEL,
        "max_rank": skills.MAX_SKILL_RANK,
        "pinnacle_rank": skills.PINNACLE_RANK,
        "pinnacles": "; ".join(
            f"{row['name']} - {row['pinnacle']}"
            for row in skills.player_skill_rows(hero, rdef, state.world_concept)
            if row["pinnacle"]
        ),
        "luck": round(luck.luck_of(hero, state)),
        "luck_pct": luck.trick_pct(luck.luck_of(hero, state)),
        "luck_max_pct": luck.MAX_PCT,
        "lucky_bonus": luck.LUCKY_BONUS,
        "trick_count": len(luck.all_tricks(state.world_concept)),
        "chat_max": chat.MAX_CHAT_HISTORY,
        "chat_chars": f"{chat.MAX_CHAT_CHARS:,}",
        "log_max": MAX_LOG,
        "talk_gemini": f"{model_context_window('gemini'):,}",
        "talk_claude": f"{model_context_window('claude'):,}",
        "talk_full": f"{chat.AUTO_COMPACT_THRESHOLD:.0%}",
    }


def _hits(page: Page, low: str) -> int:
    return len(set(page.words.findall(low)))


def look_up(
    state: GameState, rules: RulesInterface, question: str, earlier: str = "", limit: int = 3
) -> list[str]:
    """Return the pages that answer ``question``, the best one first.

    A question that opens no page, such as "and why didn't it work?", is about ``earlier``.
    """
    ranked: list[Page] = []
    for text in (question.lower(), earlier.lower()):
        ranked = sorted((p for p in pages() if _hits(p, text)), key=lambda p: -_hits(p, text))
        if ranked:
            break
    current = quests.current_quest(state)
    if current is not None and any(p.title == _QUESTS for p in ranked):
        also = _QUEST_PAGES.get(quests.quest_kind(current))
        first = [p for p in pages() if p.title in (_QUESTS, also)]
        ranked = first + [p for p in ranked if p not in first]
    if not ranked:
        return []
    values = _values(state, rules)
    return [
        f"{p.title}\n" + re.sub(r"\{\{(\w+)\}\}", lambda m: str(values[m[1]]), p.text)
        for p in ranked[:limit]
    ]
