# The handbook of the Game Master

Each page has a title, a line of words that open it, and its text. `handbook.py` picks pages by
the words of a question and fills in the values in double braces from the running game.

## Altars and favor
words: altar, consecrat, convert, sacrific, offering, patron, oath, desecrat, shatter, favor, favour, piety, god, deity, worship
Stand on an altar and press j. Then: p prays for a World Law, s sacrifices an item, o swears a patron oath, c consecrates the altar to another god, X desecrates it.
Consecrate: j, then c, then the letter before the god's name in the list. The present owner is not in the list, so the letters differ between altars: go by the name. The new god gives +{{convert_gain}} favor, the previous owner -{{convert_wrath}}. It can be done again at once, so a wrong choice is put right by pressing j, then c, and choosing the right god; that costs {{convert_wrath}} favor with the god who loses the altar. There is no need to desecrate first.
Desecrate: -{{desecrate_loss}} favor with the owner, +{{desecrate_rival}} with rivals, and the oath is lost if it was the patron. A shattered altar only offers c, and then no god gets angry.
Sacrifice: a quarter of the item's value as favor, {{offer_min}} to {{offer_max}}. An item that suits the god gives half as much again, at most {{offer_best}}. The item is gone.
Patron: needs {{patron_min}} favor, gives +{{patron_gain}} and counts as one tier higher. Leaving a patron for another costs {{patron_left}} favor with the old one.
Deeds: each god likes some deeds ({{liked}}) and dislikes others ({{disliked}}), and reacts at most once in {{reaction_turns}} turns. The codex (K) lists the gods and what their favor does.
Tiers: Favored from 20, Devoted from 50, Champion from 80; Disfavored below -19, Anathema below -59.

## Prayer and World Laws
words: pray, law, miracle, gift, blessing
Stand on an altar, press j, then p, and write the wish. The god needs favor of 0 or more and rests {{prayer_rest}} turns after a prayer, half as long after a refusal. A granted prayer costs favor, less from tier Devoted on, and rivals lose {{prayer_rival}} favor. The answer is a World Law: a new rule for the whole world, monsters included. It may also hold a gift for the hero alone, such as a skill, an attribute or an ability; that is how a beast can learn to read. A refusal says why; change the wish and ask again later. The codex (K) lists the laws in force.

## Quests
words: quest, task, errand, reward, bounty, job, mission, rumor, rumour, gossip
Ask for one with j next to a person. At most {{max_quests}} are open at once. J lists them; choose one there with the arrows or its number, and the map points to it. g walks to its goal, through gates and stairs, and stops for enemies and wounds; G walks on past enemies and stops only for low life, a heavy blow, hunger, thirst, tiredness or a harmful effect. "/quests drop 1" in this chat gives one up.
Deliver: bring the item and press j next to the person. A bought or found copy counts too. A worn item must be taken off first.
Sacrifice: offer the named item (j, then s) at the named altar, while that altar belongs to the named god. If it belongs to another god now, consecrate it to the named god first. The reward is a World Law.
Consecrate: stand on the named altar and consecrate it (j, then c) to exactly the god the quest names. Another god does not count, but that can be put right at once: j, then c, and the right god. The altar menu marks the right choice with "quest". Reward: experience and +{{quest_favor}} favor with that god.
Rescue: find the locked cell, open the door with a lockpick or a kick (j asks which), and press j next to the prisoner.
Bounty: kill the boss on the lowest floor, then go back to the giver and press j.
Hunt: kill the named number of creatures, then go back and press j.
A delivery fails if the person it is for dies.
Rumor: ask a person with j "Heard any rumors?". Each knows one, about a unique item nearby: a boss on the lowest floor of a dungeon has it, or a merchant sells it. It is listed in J besides the errands and ends when the hero has the item. Only the last {{max_rumors}} are kept, and the one being followed. An errand has the map marker first; choose the rumor in J to follow it.

## Unknown items
words: recogni, identif, unknown, unidentified, apprais, strange
A thing of unknown nature shows no exact name or values. The hero tries to recognize it once. The chance is {{know_base}}% +{{know_rank}}% per rank of {{skill_appraisal}} +{{know_int}}% per point of Intelligence above 10; now it is {{know_now}}%. Another try comes only when the chance has grown. Using, wearing or selling the thing also shows what it is, at one's own risk.

## Reading, scrolls and books
words: read, scroll, book, manual, scripture, tome, literate, illiterate
Reading takes ranks of {{skill_reading}}: scrolls {{scroll_rank}}, ordinary books {{book_rank}}, unique books {{rare_rank}}. The hero {{reading_now}}. Each further rank makes scrolls {{scroll_pct}}% stronger. A text that can't be read yet is kept, not lost. Beast-like and monster-like heroes can't learn it, unless a god grants it by a law. Read with q or from the pack (i).
A manual teaches an ability. A scripture gives +{{scripture_favor}} favor with its god and {{scripture_rival}} with rivals. A unique book raises an attribute by {{rare_raise}} for good.
Where: chests in places of danger {{book_danger}} or more; unique ones in the main chest on the lowest floor from danger {{rare_danger}}. Merchants there sell them too, and other merchants from hero level {{book_level}} (unique: {{rare_level}}). A unique book costs {{rare_low}} to {{rare_high}}.

## Fighting
words: fight, combat, attack, hit, miss, shoot, bow, gun, ranged, ammo, arrow, armor, armour, damage, defen, crit, kill, dodge, aim, spell, abilit, bolt, cast, percept
Walk into an enemy to strike. t aims a ranged weapon, ENTER or j fires, Tab picks the next target, w swaps between the last melee and ranged weapon. z uses an ability, which costs {{energy}} and aims the same way. The aim starts on the closest enemy in range; a red cross means out of range or no clear line. If no enemy is in range, the aim does not open and the log tells the distance and the reach.
A hit needs d20 + Hit to reach the enemy's Defense + 6 (+ 7 for a ranged weapon). A 1 always misses, a 20 always hits. Armor takes off part of the damage. A ranged weapon in melee has -2 to hit; shooting at an adjacent enemy has -4. Ammunition is used from the pack and never equipped.
Ranged abilities (bolts, bursts, special shots) roll their aim too, with {{skill_perception}} as the aiming skill. They miss {{spell_miss}} times less often than a ranged weapon would, but at least 1% of the time, and the {{energy}} is spent anyway. Each rank of {{skill_perception}} means fewer misses, +{{spell_crit}}% chance of a critical hit and more critical damage; higher hero levels raise critical damage too. Now a critical hit does x{{spell_crit_now}} damage. {{skill_lore}} raises the normal damage. Armor does not stop abilities. Scrolls need no aim.
Look (x) describes an enemy, and j there attacks it: with a melee weapon in hand the hero walks up and strikes once, with a ranged one he comes within reach and aims. M shows every roll.
If a fight goes badly: walk away, use stairs, drink a potion (q), or stand in a doorway so that fewer can reach the hero.

## Difficulty
words: difficult, difficulty, whimsical, heroic, grim, too easy, too hard, harder, easier
"/difficulty heroic" in this chat changes it at any time, in every mode; the choices are whimsical, heroic and grim. "Set the difficulty to heroic" works too. It counts from the next hit and also sets the tone of the stories.
Whimsical: normal fights. Heroic: enemies hit 50% harder and the hero hits 25% weaker. Grim: enemies hit twice as hard and the hero hits 40% weaker. Traps, hunger and burns stay the same, and so do experience and loot.
A saved universe asks for it at the start of each new game, so the same world can be played again on another difficulty.

## Food, water and sleep
words: hungry, hunger, food, eat, thirst, water, drink, sleep, tired, rest, starv, waterskin, heal, recover
From full to empty: {{needs}}. Below {{need_low}} it is low; below {{need_critical}} the hero is weaker. Without any food or water the hero loses life.
q eats or drinks from the pack. The waterskin is first there ({{sips}} drinks of +{{sip}}). j next to water drinks the fill and refills the skin. New dungeon floors have a spring, towns have a well.
Z sleeps, which also heals; not with an enemy in view. Life also comes back slowly by itself, faster with {{skill_survival}}.

## Locks and chests
words: lock, door, chest, pick, kick, cell, vault, container
Walk into a locked door or chest to try a lockpick; a failure breaks it. j next to it also offers a kick: strength and {{skill_athletics}} help, and it can hurt, but never kills. Look (x) shows the odds. The main chest is on the lowest floor. Containers open by walking onto them.

## Trade
words: trade, merchant, buy, sell, shop, price, gold, money, caps, coin, expensive, bargain
Walk into a merchant; one stands at every dungeon entrance. The hero now pays {{buy_now}}% of an item's value and gets {{sell_now}}%. Charisma and {{skill_persuasion}} improve that. Goods are renewed after about {{restock}} turns.

## Levels and skills
words: level up, levelup, leveling, skill, attribute, experience, xp, rank, point, train, stronger, progress
Experience comes from kills and quests. Each level gives {{stat_points}} attribute point and {{skill_points}} skill points; spend them on the character screen (@). A skill goes up to rank {{max_rank}}. Gear, laws and unique books can raise values too.

## Saving and death
words: save, die, dying, death, dead, grave, quit, load, permadeath
S saves and quits; the game goes on from there. Q quits without saving. Death is final: the hero goes to the Hall of Legends (L).

## Talking and free actions
words: talk, npc, speak, persuade, free-text, free text, anything, special action
j is the key for everything here: it picks up, talks, trades, turns to an altar, takes stairs, opens, and drinks; it asks if there are several things and waits a turn if there are none. In look mode (x), j walks to the chosen spot, also an unexplored one, fetches an item, or goes for an enemy. The key & takes any action in plain words, such as "I push the statue over"; the Game Master sets a roll or refuses. In this chat (/), an order in plain words such as "loot this floor", "loot, don't stop" (which also explores the rest of the floor) or "sell the spare swords" is carried out for the player, and any key stops it.

## Autopilot: the GM plays
words: autopilot, autoplay, self-play, plays itself, play for me, play by itself, take over
Type "/autopilot go" in this chat and the GM plays: explores, fights, does quests, trades, spends points, and keeps the hero fed, rested and healed. A goal may follow: level 10, level up, quest, quests, gold 500, depth 3, explore, surface, turns 200, or any wish in plain words. Without a goal it goes on until stopped. Any key stops it, and the keys then go to the map at once. Each decision is one AI call, and death is final, so save first. It ends by itself at the goal, at death, when the model stops answering, or when nothing comes of its decisions. "/autopilot" alone lists the single orders.
