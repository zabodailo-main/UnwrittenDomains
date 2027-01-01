# The handbook of the Game Master

Each page has a title, a line of words that open it, and its text. `handbook.py` picks pages by
the words of a question and fills in the values in double braces from the running game.

The reader is the Game Master, a model that pays for every word: facts, exact keys, no repetition.
The keys themselves are in `UI_CONTROLS_SUMMARY`, which he always has. Without AI the chat shows
the best page to the player, so write whole sentences.

## Altars and favor
words: altar, consecrat, convert, sacrific, offering, patron, oath, desecrat, shatter, favor, favour, piety, god, deity, worship
Stand on an altar and press j. Then: p prays for a World Law, s sacrifices an item, r reshuffles the PINNACLE bonuses for a unique item, o swears a patron oath, c consecrates the altar to another god, X desecrates it.
Consecrate: j, then c, then the letter before the god's name in the list. The present owner is not in the list, so the letters differ between altars: go by the name. The new god gives +{{convert_gain}} favor, the previous owner -{{convert_wrath}}. It can be done again at once, so a wrong choice is put right by pressing j, then c, and choosing the right god; that costs {{convert_wrath}} favor with the god who loses the altar. There is no need to desecrate first.
Desecrate: -{{desecrate_loss}} favor with the owner, +{{desecrate_rival}} with rivals, and the oath is lost if it was the patron. A shattered altar only offers c, and then no god gets angry.
Sacrifice: a quarter of the item's value as favor, {{offer_min}} to {{offer_max}}. An item that suits the god gives half as much again, at most {{offer_best}}. The item is gone.
Patron: needs {{patron_min}} favor, gives +{{patron_gain}} and counts as one tier higher. Leaving a patron for another costs {{patron_left}} favor with the old one.
Deeds: each god likes some deeds ({{liked}}) and dislikes others ({{disliked}}), and reacts at most once in {{reaction_turns}} turns. The codex (c) lists the gods and what their favor does.
Tiers: Favored from 20, Devoted from 50, Champion from 80; Disfavored below -19, Anathema below -59.

## Prayer and World Laws
words: pray, law, miracle, gift, blessing
Stand on an altar, press j, then p, and write the wish. The god needs favor of 0 or more and rests {{prayer_rest}} turns after a prayer, half as long after a refusal. A granted prayer costs favor, less from tier Devoted on, and rivals lose {{prayer_rival}} favor. The answer is a World Law: a new rule for the whole world, monsters included. It may also hold a gift for the hero alone, such as a skill, an attribute or an ability; that is how a beast can learn to read. A refusal says why; change the wish and ask again later. The codex (c) lists the laws in force.

## Quests
words: quest, task, errand, reward, bounty, job, mission, rumor, rumour, gossip, directions, nearest
Ask for one with j next to a person. The list holds {{max_quests}} of any kind, rumors included; a new one pushes out the oldest, never the one being followed. J lists them; choose one there with the arrows or its number, and the map points to it. g walks to its goal, through gates and stairs, and stops for enemies and wounds; G walks on past enemies and stops only for low life, a heavy blow, hunger, thirst, tiredness or a harmful effect. "/quests drop 1" in this chat, or d twice in J, gives one up.
Who gives what: priests sacrifice, consecrate, desecrate (rescue if no altar fits); merchants supply; leaders and nobles bounty, hunt; everyone else deliver, rescue.
Desecrate: stand on the named altar, press j, then X. It costs {{desecrate_loss}} favor with its owner and gives +{{desecrate_favor}} with the priest's god. Consecrating it to the priest's god counts too. The quest fails if the altar goes to a third god.
Supply: bring the named item to the named merchant and press j, or sell it to them. They pay more than usual.
Deliver: bring the item and press j next to the person. A bought or found copy counts too. A worn item must be taken off first.
Sacrifice: offer the named item (j, then s) at the named altar, while that altar belongs to the named god. If it belongs to another god now, consecrate it to the named god first. The reward is a World Law.
Consecrate: stand on the named altar and consecrate it (j, then c) to exactly the god the quest names. Another god does not count, but that can be put right at once: j, then c, and the right god. The altar menu marks the right choice with "quest". Reward: experience and +{{quest_favor}} favor with that god.
Rescue: find the locked cell, open the door with a lockpick or a kick (j asks which), and press j next to the prisoner.
Bounty: kill the boss on the lowest floor, then go back to the giver and press j.
Hunt: kill the named number of creatures, then go back and press j.
A delivery fails if the person it is for dies.
Rumor: ask a person with j "Heard any rumors?". Each knows one, about a unique item nearby: a boss on the lowest floor of a dungeon has it. Merchants may also name what another merchant sells. It is a quest like any other and ends when the hero has the item.
Place: ask a person the way ("Where is the nearest altar?"), also to a trader, water, town, dungeon, the stairs, or a name. It becomes the current quest, has no reward and ends on arrival; then the quest chosen before is current again.

## Unknown items
words: recogni, identif, unknown, unidentified, apprais, strange
A thing of unknown nature shows no exact name or values. The hero tries to recognize it once. The chance is {{know_base}}% +{{know_rank}}% per rank of {{skill_appraisal}} +{{know_int}}% per point of Intelligence above 10; now it is {{know_now}}%. Another try comes only when the chance has grown. Using, wearing or selling the thing also shows what it is, at one's own risk.

## Reading, scrolls and books
words: read, scroll, book, manual, scripture, tome, literate, illiterate
Reading takes ranks of {{skill_reading}}: scrolls {{scroll_rank}}, ordinary books {{book_rank}}, unique books {{rare_rank}}. The hero {{reading_now}}. Each further rank makes scrolls {{scroll_pct}}% stronger. A text that can't be read yet is kept, not lost. Beast-like and monster-like heroes can't learn it, unless a god grants it by a law, but gear with a Reading bonus lets them read while they wear it. Read with q or from the bag (b).
A manual teaches an ability. A scripture gives +{{scripture_favor}} favor with its god and {{scripture_rival}} with rivals. A unique book raises an attribute by {{rare_raise}} for good.
Where: chests in places of danger {{book_danger}} or more; unique ones in the main chest on the lowest floor from danger {{rare_danger}}. Merchants there sell them too, and other merchants from hero level {{book_level}} (unique: {{rare_level}}). A unique book costs {{rare_low}} to {{rare_high}}.

## Fighting
words: fight, combat, attack, hit, miss, shoot, bow, gun, ranged, ammo, arrow, armor, armour, damage, defen, crit, kill, dodge, aim, spell, abilit, bolt, cast, percept
Walk into an enemy to strike. t aims a ranged weapon, ENTER or j fires, Tab picks the next target, w swaps between the last melee and ranged weapon. With a melee weapon in hand, t first changes to the ranged one, which takes a turn; without one it throws knives or spears. Walking into an enemy with a ranged weapon in hand first changes to the melee weapon and its shield, which takes a turn; the next step strikes. A two-handed weapon (2H) leaves no room for a shield. z uses an ability, which costs {{energy}} and aims the same way. The aim starts on the closest enemy in range; a red cross means out of range or no clear line. If no enemy is in range, the aim does not open and the log tells the distance and the reach.
A hit needs d20 + Hit to reach the enemy's Defense + 6 (+ 7 for a ranged weapon). A 1 always misses, a 20 always hits. Armor takes off part of the damage. A ranged weapon in melee has -2 to hit; shooting at an adjacent enemy has -4. Ammunition is used from the pack and never equipped.
Ranged abilities (bolts, bursts, special shots) roll their aim too, with {{skill_perception}} as the aiming skill. They miss {{spell_miss}} times less often than a ranged weapon would, but at least 1% of the time, and the {{energy}} is spent anyway. Each rank of {{skill_perception}} means fewer misses, +{{spell_crit}}% chance of a critical hit and more critical damage; higher hero levels raise critical damage too. Now a critical hit does x{{spell_crit_now}} damage. {{skill_lore}} raises the normal damage. Armor does not stop abilities. Scrolls need no aim.
Look (x) starts on the first thing in sight, x/X step to the next/previous, movement keys aim freely, ESC ends it. It describes an enemy, and j there attacks it: with a melee weapon in hand the hero walks up and strikes once, with a ranged one he comes within reach and aims. M shows every roll.
If a fight goes badly: walk away, use stairs, drink a potion (q), or stand in a doorway so that fewer can reach the hero.

## Difficulty
words: difficult, difficulty, deadly, win, victory, end of the game, whimsical, heroic, grim, too easy, too hard, harder, easier
"/difficulty heroic" in this chat changes it at any time, in every mode; the choices are whimsical, heroic and grim. "Set the difficulty to heroic" works too. It counts from the next hit and also sets the tone of the stories.
Whimsical: normal fights. Heroic: enemies hit 50% harder and the hero hits 25% weaker. Grim: enemies hit twice as hard and the hero hits 40% weaker. Traps, hunger and burns stay the same, and so do experience and loot.
Above level {{calm_level}}, every level makes the world deadlier, in every mode, and fights no longer get easier: at level {{last_level}} enemies hit {{doom_hits}} times as hard, each hit costs at least {{doom_least}} of the full health, and the hero hits {{doom_weaker}} weaker. Creatures whose danger is less than a third of the hero's level give no experience then.
A saved universe asks for it at the start of each new game, so the same world can be played again on another difficulty.

## Food, water and sleep
words: hungry, hunger, food, eat, thirst, water, drink, sleep, tired, rest, starv, waterskin, heal, recover
From full to empty: {{needs}}. Below {{need_low}} it is low; below {{need_critical}} the hero is weaker. Without any food or water the hero loses life.
e lists only the food in the pack, to eat it. q lists the whole pack: it eats, drinks, reads, and puts gear on or takes it off. The waterskin is first there ({{sips}} drinks of +{{sip}}). j next to water drinks the fill and refills the skin. New dungeon floors have a spring, towns have a well.
The GM jokes once when a need gets low and says what helps. When hunger or thirst becomes deadly, the GM warns in red, again and again, with the turns that are left. Z sleeps, which also heals; not with an enemy in view. Life also comes back slowly by itself, faster with {{skill_survival}}.

## Locks and chests
words: lock, door, chest, pick, kick, cell, vault, container
Walk into a locked door or chest to try a lockpick; a failure breaks it. j next to it also offers a kick: strength and {{skill_athletics}} help, and it can hurt, but never kills. Look (x) shows the odds. The main chest is on the lowest floor. Containers open by walking onto them.

## Trade
words: trade, merchant, buy, sell, shop, price, gold, money, caps, coin, expensive, bargain
Walk into a merchant, or ask "What do you sell?" in a talk; one stands at every dungeon entrance. A priest beside every altar sells only scrolls, potions and books. The hero now pays {{buy_now}}% of an item's value and gets {{sell_now}}%. Charisma and {{skill_persuasion}} improve that. What the hero wears and the other weapon set are not for sale; equip that weapon and take it off to sell it. Goods are renewed after about {{restock}} turns.

## Levels and skills
words: level up, levelup, highest level, max level, win, victory, leveling, skill, attribute, experience, xp, rank, point, train, stronger, progress, pinnacle, reshuffl
Experience comes from kills and quests. Who reaches level {{win_level}} wins: the run ends with a victory and a place in the Hall of Legends. Few survive the levels before it. Each level gives {{stat_points}} attribute point and {{skill_points}} skill points; spend them on the character screen (@). A skill goes up to rank {{max_rank}}, and one more point takes it to its PINNACLE (rank {{pinnacle_rank}}): a wild bonus that suits the skill. Most are feats that happen by chance while the skill is used, and the log names them when they do; bosses never die at once from one. Only trained ranks count for it, not gear or gifts. Each world draws its bonuses once. Here they are: {{pinnacles}}. To draw new ones for all skills, stand on an altar, press j, then r, and give up a unique item; a hero with a PINNACLE then loses its old bonus and gets the new one. Gear, laws and unique books can raise values too.

## Luck
words: luck, lucky, fortune, trick, tonic, unlucky, cheat
Luck is an attribute like Strength. When a roll fails, luck may play a trick that turns it into a success: for attacks, dodging, damage, armor, healing, skill checks, loot, locks and recognizing things. It never spoils a good roll. The hero's luck is {{luck}}, a chance of {{luck_pct}}% per failed roll; each point adds 1%, up to {{luck_max_pct}}%. Ways to get more: attribute points at a level-up, gear, a Four-Leaf Tonic (+1 for good) and a Scroll of Fortune (+{{lucky_bonus}} for a while). Only creatures with "Lucky" in their name drop these two, and they always drop one of them; such creatures play tricks on the hero too. This world knows {{trick_count}} tricks, and the AI invents more from time to time.

## Saving and death
words: save, saving, universe, die, dying, death, dead, grave, quit, load, permadeath
S saves and quits; the game goes on from there. Q quits without saving, but asks first: only y quits, any other key goes back to the game. Q also quits while a world or hero is being created. U, or "/save-universe name" in this chat, saves the world with its maps and pictures, so that new games can start in it. Death is final: the hero goes to the Hall of Legends (H).

## Talking and free actions
words: talk, npc, speak, persuade, free-text, free text, anything, special action
j is the key for everything here: it picks up, talks, trades, turns to an altar, takes stairs, opens, and drinks; it asks if there are several things and waits a turn if there are none. In look mode (x), j walks to the chosen spot, also an unexplored one, fetches an item, or goes for an enemy. In a talk (j next to a person), the hero gets what they ask for: "What do you sell?" opens the trade with a merchant, "Who is watching over me?" names the gods who favor the hero and what that gives, and work, rumors, directions, dangers and laws come from the running game. The key & takes any action in plain words, such as "I push the statue over"; the Game Master sets a roll or refuses. In this chat (/), an order in plain words such as "loot this floor", "loot, don't stop" (which also explores the rest of the floor) or "sell the spare swords" is carried out for the player, and any key stops it.

## Autopilot: the GM plays
words: autopilot, autoplay, self-play, plays itself, play for me, play by itself, take over
Type "/autopilot go" in this chat and the GM plays: explores, fights, does quests, trades, spends points, and keeps the hero fed, rested and healed. A goal may follow: level 10, level up, quest, quests, gold 500, depth 3, explore, surface, turns 200, or any wish in plain words. Without a goal it goes on until stopped. Any key stops it, and the keys then go to the map at once. Each decision is one AI call, made by the model for Autopilot in the settings, and death is final, so save first. It ends by itself at the goal, at death, when the model stops answering, or when nothing comes of its decisions. "/autopilot" alone lists the single orders.

## Exploring and travel
words: explor, travel, walk, move, moving, movement, stair, floor, dungeon, town, entrance, exit, leave, enter, climb, descend, ascend, surface, loot, pick up
j on stairs or an entrance takes them; walking off the border of a town leaves it. x, then j, walks to any spot, also towards an unexplored one. g walks to the quest goal. Walks stop for a new enemy, a wound or any key.
Gold and containers (&) are taken by walking onto them, other items with j. l gathers all in sight and opens containers; L does so past enemies.
Orders in this chat do the same in plain words: "explore", "go to the stairs", "go to town" (the nearest), "go to" and the name of a known town or dungeon, "pick up everything on this floor", "climb to the surface", "continue".

## The screen and the GM chat
words: screen, chat, layout, interface, ui, sided, folded, fold, unfold, window, panel, pane, column, sidebar, mouse, mouse wheel, click, touchpad, trackpad, pin, unpin, bar, full screen, fullscreen, history, context, remember, memory, forget
The chat has two states: sided (beside the map) and folded (a strip below it). The key \ switches between them, on the map or while the chat prompt is empty. The same switch is p in the settings (=). It stays as chosen. There is no command for it, and a player who has typed something must send or delete it first.
/ starts typing, Tab or ESC goes back to the map; Tab keeps the draft. PgUp, PgDn and the mouse wheel scroll. The log is part of the chat; M shows it alone, with every roll.
Mouse: a click on the map walks there, takes, opens, talks or attacks; on yourself it is j. With an enemy in sight, a click on the floor is one step. A right click (two fingers) or Ctrl+click lists all actions. A click on a hint like [b] bag presses the key, in lists the first click selects and the second confirms, and one in the chat starts typing. b in the settings (=) turns clicks off.
Folded, the stats stand left of the map if the window has 22 columns more than the level is wide (102 for a whole dungeon floor), and the quest, what is in sight, gear and supplies stand right of it from 131 columns on. Otherwise they are below the map. Pictures need 14 rows of chat; a taller window or the sided chat brings them back.
The lines beside the map and the border have the color of the hero's health, green to red. Food is brown, water dark blue, sleep dark purple; each turns yellow, then red, when low.
"/clear" empties the chat; "/compact" makes the GM forget the talk so far but keeps the text. The world and its lore stay in both cases.
The chat keeps its last {{chat_max}} entries: talk, comments, pictures and notes together, each up to {{chat_chars}} characters. Older ones drop out. The log in it has its own limit of {{log_max}} messages. The GM itself reads only the last {{talk_lines}} of them, those of this level first, next to the facts of the moment. Everything together is kept below {{talk_window}} tokens for every model, so that answers are quick and cheap; what matters least for the question is left out first. Quests, lore and the chronicle are kept apart from it. "/context" shows how full it is.

## Settings, AI models and quota
words: setting, option, theme, color, colour, border, glyph, model, gemini, claude, ollama, local, offline, online, quota, budget, token, credit, slow, reasoning, thinking, narrator, preset, language, russian, english, translat
= opens the settings. t changes the color theme, v the border ("/deco" too), g the glyphs, p the chat (sided or folded), a automatic pictures, r pixel art, n the narrator. o picks a set of AI models for all tasks, from local only to full throttle. In local only, just gemma4:12b builds new worlds (about 7 minutes) and answers prayers; other local models leave The Old Law and stock boons. The arrows and ENTER choose the model of one task: Chat and story, Autopilot, Narrator, World building, World growth, Prayers, Small jobs, Pictures. l turns local models (Ollama) on or off, L picks the local model. i opens the log of the chosen task: each AI job with time, model and tokens, ENTER for the full request and answer, a for all tasks. s saves the settings for later games; ESC closes.
In this chat: "/model" picks the GM's model, "/model roles" lists the model of each task, "/model autopilot local" changes one, "/context" shows the size of the talk and the tokens used, "/think" shows or hides the GM's reasoning. A smaller or local model saves quota. Without AI the game goes on with its stock texts, and simple orders still work.
- `w` in the settings makes the AI write new texts in Russian, or in English again; `s` keeps the choice. The interface and built-in texts stay English, and what the world already has isn't translated. A world made while Russian is on is Russian from the start.

## Sound
words: sound, stairs, creak, page turn, footsteps, yawn, cattle, cow, sheep, murmur, cough, stomach, growl, audio, echo, clang, material, noise, volume, loud, quiet, mute, unmute, silent, silence, music, tune, playlist, song, album, track, youtube, midi, aphex, jungle, techno, mpv, hear, voice
v or V opens the Sound screen, as does f in the settings (=). It has all controls: the volume, events, creatures, places and music, each from 0 to 10, and the source of the music. There, v turns all sound on or off and V only the music. The game remembers it. "Music source" there has two choices. The usual one streams the Richard D. James Album by Aphex Twin from YouTube, a random track for each place, and a random classic jungle or techno track for fights. All fights share that track: it waits between them and goes on where it was, until it is over or N is pressed in a fight. Tracks are always crossfaded, never cut; after N the old tune is heard until the new one has loaded. It needs the programs mpv and yt-dlp and a network, and the AI composes nothing. The player can ask the GM to play any other music, or type /music play <words>, /music mix <words> for several tracks, /music next, /music default for the album again, /music off and on; /music alone tells what is playing. "Peace music" and "Battle music" on the Sound screen set what is always heard outside of fights and in them: ENTER, then words as for a search on YouTube; an empty line brings the usual music back. /music peace <words> and /music battle <words> do the same, and the GM can too. The other source is Generated MIDI, made by the game and the AI. It follows the scene: travel, town, dungeon, desert, altar, fight, dungeon lord. Its style (folk, castle like Heroes, saga like Morrowind, metal like Doom, wasteland like Fallout, synth, chip) fits the world, or is chosen there under "Music style". The AI writes seven pieces for each world, and three more for a mood in the background when nearly all of its pieces were heard; they play after the current tune. All are saved and shared with other worlds of the same style. The log tells when new sounds, voices or music were added and under which names. ENTER on "Written music" asks for more, ENTER on "Music volume" plays another tune. N, on the map or there, deletes the tune that is playing and starts another: it stays away until the game is started again, and the third time it is removed for good and never played again. This counts for both sources. Events, the voices of creatures and quiet sounds of the place around the hero are made by the game. Every event has several sounds that are shuffled, so the same one never comes twice in a row. Stairs creak under three slow steps, duller going down and brighter going up, and every staircase has its own sound. So has every book and scroll: three slow page turns. ENTER on "Creature voices" asks the AI for voices that suit this world; new worlds get them by themselves. Things that are picked up sound like what they are made of: metal rings and scrapes, wood thuds, glass clinks, paper rustles. A tired hero yawns, a hungry stomach growls, a thirsty hero smacks, swallows and clears the throat, and coughs when parched: more often the lower the meter is. Sleep, food or a drink ends it. Sounds of things and of the body are short and close, with hardly any echo. Only a new level, a completed quest, a unique item picked up or bought and the voices of ghosts and other spirits have a long echo of their own. For the other sounds, the walls around the hero make the echo. Now and then the GM adds new sounds that suit the place; "New sounds" there turns that off, and the screen shows the AI calls and tokens the sounds have used. Towns of ancient and medieval worlds have cattle and murmuring people. Sounds like machines are only heard in modern and sci-fi worlds. There is no sound over SSH or without a player such as afplay, pw-play, paplay or aplay.

## Pictures
words: picture, image, illustrat, artwork, draw, portrait, gallery, library, pixel, animat, nano, import, download
"/draw rat" shows or draws a rat, "/draw" the scene, "/draw me" the hero, "/draw new rat" another version. It takes about a minute and play goes on. "/view" shows the latest picture full screen. "/autoart off" stops automatic ones, "/pixelart off" draws with letters.
Pictures have a quota of their own. When it is used up, or to save it: "/web rat" copies a prompt ("/web" alone: for all that is missing, "/web hero": the turning hero on the character screen). Paste it into gemini.google.com and download the picture; the game finds it in Downloads by itself for an hour, after that "/import" adds it. If Gemini answers with text instead of a picture, paste the prompt into a new thread.
"/library" counts the pictures and tells what is missing; "/library sync" fetches shared ones. "/library share on" also uploads the player's own, for everyone to see.
