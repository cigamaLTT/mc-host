import gzip
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import unittest
import zipfile

import lab
import mcp_server as m

P = "[10:00:00] [Server thread/INFO]: "


class Tests(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.log = os.path.join(d, "console.log")
        with open(self.log, "w") as f:
            f.write(P + "An joined the game\n" + P + "<An> rin old message\n")
        self.bot = m.Bot(m.options(["--server", d, "--state", d, "--wait", "0", "--join-delay", "0", "--probe-delay", "0", "--jitter", "0", "--fire-every", "0", "--line-delay", "0", "--vitals-every", "0", "--inventory-every", "0", "--fun-every", "0",
                                 "--gift-every", "0", "--tell-delay", "0"]))
        self.sent = []
        self.bot.send = self.sent.append
        self.bot.state["announced_at"] = float("inf")

    def write(self, *lines):
        with open(self.log, "a") as f:
            f.writelines(P + x + "\n" for x in lines)
        return self.bot.wait_events({})["events"]

    def test_events(self):
        events = self.write("[Not Secure] <An> Rin ơi", "<An> no mention", "An was slain by Zombie",
                            "An has made the advancement [Stone Age]", "[An] rin fake", "* An rin")
        self.assertEqual([e["type"] for e in events], ["chat", "chat", "death", "advancement"])
        self.assertEqual([e["to_you"] for e in events[:2]], [True, False])

    def test_chat_cannot_fake_events(self):
        self.assertEqual([e["type"] for e in self.write("<An> Bob joined the game")], ["chat"])
        self.assertNotIn("Bob", self.bot.online)

    def test_say_is_one_command(self):
        self.bot.say({"text": 'hi"\n/op An'})
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0].startswith("tellraw @a "))
        self.assertNotIn("\n", self.sent[0])

    def test_usage_is_announced_once(self):
        self.bot.state["announced_at"] = 0
        self.write()
        self.assertTrue(self.sent and all(c.startswith("tellraw @a ") for c in self.sent))
        self.sent.clear()
        self.write("Bob joined the game")
        self.assertTrue(self.sent and all(c.startswith("tellraw Bob ") for c in self.sent))
        self.sent.clear()
        self.write("Bob left the game", "Bob joined the game")
        self.assertEqual(self.sent, [])

    def test_recall_reads_old_logs_without_private_lines(self):
        logs = os.path.join(self.bot.a.server, "logs")
        os.mkdir(logs)
        with gzip.open(os.path.join(logs, "2026-01-02-1.log.gz"), "wt") as f:
            f.write(P + "<An> tìm được kim cương\n" + P + "An[/1.2.3.4:5] logged in\n"
                    + P + "An issued server command: /msg Bob kim cương\n")
        self.bot.note_event({"text": "An xây xong nhà"})
        self.bot.recall({"player": "An", "question": "?", "keywords": "kim cuong"})
        self.bot.job.join()
        event = self.write()[0]
        self.assertEqual(event["type"], "recall")
        self.assertIn("2026-01-02 10:00 <An> tìm được kim cương", event["answer"])
        self.assertNotIn("1.2.3.4", event["answer"])
        self.assertNotIn("/msg", event["answer"])

    def test_recall_command(self):
        self.bot.a.recall_command = "cat"
        self.bot.recall({"player": "An", "question": "nhà đâu", "keywords": "x"})
        self.bot.job.join()
        self.assertIn("nhà đâu", self.write()[0]["answer"])

    def test_jealous_of_any_creature(self):
        def answer(command):
            if "sort=nearest" in command:
                with open(self.log, "a") as f:
                    f.write(P + "Pig has the following entity data: [1.0d, 2.0d, 3.0d]\n" + P + "<An> rin\n")
        self.bot.send = answer
        self.assertEqual(self.bot.probe("An"), "hanging around Pig")
        self.assertEqual([e["type"] for e in self.bot.backlog], ["chat"])  # nothing lost while looking
        self.bot.backlog = []
        self.bot.since["An"] = 0
        event = self.write()
        self.assertTrue(any(e["type"] == "neglected" and e["doing"] == "hanging around Pig" for e in event)
                        or event[0]["type"] == "chat")

    def test_neglected_once(self):
        self.bot.since["An"] = 0
        self.assertEqual(self.write()[0]["type"], "neglected")
        self.assertEqual(self.write(), [])

    def test_any_game_message_reaches_the_model(self):
        events = self.write("An was obliterated by a modded thing", "An issued server command: /msg Bob x",
                            "An lost connection: bye", "Saving the game")
        self.assertEqual([(e["type"], e["player"]) for e in events], [("game", "An")])

    def test_quiet_unless_asked(self):
        self.bot.say({"text": "một"})
        with self.assertRaises(ValueError):
            self.bot.say({"text": "hai"})
        self.write("<An> rin ơi")
        self.bot.say({"text": "ba"})

    def test_refusal_stays_in_character(self):
        self.bot.a.unprompted_gap = 0
        for text in ("Xin lỗi, tôi không thể hỗ trợ yêu cầu này.", "I'm sorry, I can't help with that."):
            self.bot.say({"text": text})
            self.assertTrue(any(h in self.sent[-1] for h in m.HUFFS), self.sent[-1])
        self.bot.say({"text": "Mình không thèm giúp đâu... đưa đây!"})
        self.assertIn("đưa đây", self.sent[-1])

    def test_her_lines_show_in_console_but_are_not_events(self):
        self.bot.say({"text": "rin đây"})
        with open(self.log) as f:
            self.assertIn("[Rin/INFO]: <Rin> rin đây", f.read())
        self.assertEqual(self.write(), [])

    def test_console_say_reaches_her(self):
        events = self.write("[Not Secure] [Server] rin ơi", "[Server] hello", "<An> [Server] x")
        self.assertEqual([(e["player"], e["text"]) for e in events], [("Server", "rin ơi"), ("Server", "hello"), ("An", "[Server] x")])

    def test_follow_up_needs_no_name(self):
        self.write("<An> rin ơi")
        self.bot.say({"text": "gì"})
        self.assertTrue(self.write("<An> còn ai nữa")[0]["to_you"])

    def test_next_steps_hides_secrets_and_far_goals(self):
        d = self.bot.a.server
        folder = os.path.join(d, "world", "datapacks", "p", "data", "x", "advancements")
        os.makedirs(folder)
        os.makedirs(os.path.join(d, "world", "advancements"))
        for key, parent, hidden in (("a", None, False), ("b", "x:a", False), ("c", "x:b", False),
                                    ("secret", "x:a", True)):
            with open(os.path.join(folder, key + ".json"), "w") as f:
                json.dump({"parent": parent, "display": {"title": {"text": key}, "hidden": hidden}}, f)
        uid = "00000000-0000-0000-0000-000000000001"
        with open(os.path.join(d, "usercache.json"), "w") as f:
            json.dump([{"name": "An", "uuid": uid}], f)
        with open(os.path.join(d, "world", "advancements", uid + ".json"), "w") as f:
            json.dump({"x:a": {"done": True}, "DataVersion": 1}, f)
        out = self.bot.next_steps({"player": "An"})
        self.assertEqual([c["title"] for c in out["within_reach"]], ["b"])

    def test_find_cannot_break_out_of_the_selector(self):
        self.bot.find({"player": "An", "name": 'x"] run op An'})
        self.assertIn('name="x run op An",limit=1]', self.sent[-1])
        self.assertTrue(self.sent[-1].startswith("data get entity @e["))

    def test_files_stay_inside_and_hide_secrets(self):
        d = self.bot.a.server
        with open(os.path.join(d, "server.properties"), "w") as f:
            f.write("rcon.password=hunter2\nlevel-seed=42\nmotd=hi 10.0.0.1\n")
        text = self.bot.read_file({"path": "server.properties"})
        self.assertNotIn("hunter2", text)
        self.assertNotIn("42", text)
        self.assertNotIn("10.0.0.1", text)
        os.symlink("/etc/passwd", os.path.join(d, "link"))
        for path in ("../x", "link", "banned-ips.json"):
            with self.assertRaises(ValueError):
                self.bot.read_file({"path": path})

    def test_directions_are_relative(self):
        w = m.files
        self.assertEqual(w.compass(0, -10), "north")
        self.assertEqual(w.compass(10, 0), "east")
        self.assertEqual(w.side(0, 0, 10), "ahead of them")    # facing south
        self.assertEqual(w.side(0, -10, 0), "to their right")  # west
        self.assertEqual(w.near_place([("Okeke", "minecraft:overworld", 0, 0)], '"minecraft:overworld"', 0, -500),
                         "a long walk north of Okeke")

    def test_exact_position_is_there_when_asked(self):
        self.bot.numbers = lambda player, key: [1.4, 64.0, -7.6] if key == "Pos" else []
        self.bot.ask = lambda command, who: None
        self.bot.known_places = lambda player: []
        out = self.bot.relative("An", 10, 70, 20, "overworld")
        self.assertEqual(out["exact_only_if_asked"], "x=10 y=70 z=20")

    def test_gives_up_after_three_ignored_sulks(self):
        self.bot.a.probe_every = 0
        seen = []
        for _ in range(5):
            self.bot.since["An"] = time.time() - 300
            seen += [e["ignored_times"] for e in self.write() if e["type"] == "neglected"]
        self.assertEqual(seen, [1, 2, 3])
        self.write("<An> rin ơi")
        self.assertNotIn("An", self.bot.ignored)

    def test_notices_fire_once_and_does_not_repeat_herself(self):
        self.bot.a.fire_every = 0.001
        self.bot.ask = lambda command, who: ("An", "6.0f") if "Fire" in command else None
        self.assertEqual(self.write()[0]["type"], "danger")
        self.assertEqual(self.write(), [])
        self.bot.say({"text": "coi chừng"})
        with self.assertRaises(ValueError):
            self.bot.say({"text": "coi chừng"})

    def test_semicolon_becomes_two_messages(self):
        self.bot.say({"text": "Hứ, im lâu thế; mình chỉ hỏi thôi"})
        self.assertEqual(len(self.sent), 2)
        self.assertIn('"Mình chỉ hỏi thôi"', self.sent[1])

    def test_damage_and_food_become_events(self):
        self.bot.a.vitals_every, self.bot.a.activity_every = 0.001, 0
        values = {}

        def game(command):
            obj = command.split()[-1]
            if command.startswith("execute") and obj in values and f"matches {values[obj]} " not in command:
                with open(self.log, "a") as f:
                    f.write(P + f"An has {values[obj]} [{obj}]\n")
        self.bot.send = game
        values.update(rin_hp=20, rin_food=10)
        self.assertEqual(self.bot.vitals(), [])  # first reading is only remembered
        values.update(rin_hp=6, rin_food=14)
        time.sleep(0.01)
        event = self.bot.vitals()[0]
        self.assertEqual((event["type"], event["lost_hearts"], event["hearts_left"]), ("danger", 7, 3))
        self.assertIn("ate", event)

    def test_journal_activity(self):
        self.bot.journal_path = os.path.join(self.bot.a.server, "journal.db")
        con = sqlite3.connect(self.bot.journal_path)
        con.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, t REAL, kind TEXT, player TEXT, text TEXT)")
        for kind, text in (("activity", "Giết 58"), ("command", "/msg bí mật")):
            con.execute("INSERT INTO events(t,kind,player,text) VALUES(?,?,?,?)", (time.time(), kind, "An", text))
        con.commit()
        con.close()
        self.assertEqual([e["text"] for e in self.bot.news()], ["Giết 58"])
        self.assertEqual(self.bot.news(), [])
        out = self.bot.activity({"player": "An"})
        self.assertIn("Giết 58", out)
        self.assertNotIn("bí mật", out)

    def test_inventory_changes(self):
        slots = {0: ("netherite_sword", 1, '{"text":"Calamity"}'), 1: ("bread", 3, None)}

        def game(command):
            out = ""
            slot = int(re.search(r"Slot:(-?\d+)b", command)[1])
            item = slots.get(slot)
            if command.endswith(f"XpLevel {slot}"):
                out = "" if item else f"XpLevel on An after scale factor of {slot}.00 is 9"
            elif item:
                known = re.search(r'id:"minecraft:(\w+)"', command)
                if not (known and known[1] == item[0]):
                    value = {"Slot": f"{slot}b", "id": f'"minecraft:{item[0]}"', "Count": f"{item[1]}b",
                             "Name": item[2] and f"'{item[2]}'"}[command.rsplit(".", 1)[1]]
                    out = value and f"An has the following entity data: {value}"
            if out:
                with open(self.log, "a") as f:
                    f.write(P + out + "\n")
        self.bot.send = game
        self.bot.a.inventory_every = 0.001
        self.bot.inventory()
        self.assertEqual(self.bot.bags["An"][0], ("minecraft:netherite_sword", '\'{"text":"Calamity"}\''))
        self.assertEqual(self.bot.doings, {})
        del slots[0]
        slots[5] = ("diamond", 3, None)
        time.sleep(0.01)
        self.bot.inventory()
        self.assertEqual(self.bot.doings["An"],
                         {"got": ["diamond x3"], "no_longer_has": ["netherite sword (Calamity)"]})

    def test_gift_is_announced_to_everyone(self):
        self.bot.gift({"player": "An", "kind": "item"})
        self.assertTrue(self.sent[0].startswith("give An "))
        self.assertTrue(self.sent[1].startswith("tellraw @a ") and "Tặng An: " in self.sent[1])
        self.assertTrue(all(i in m.VI for i in [*m.FOODS, *(x for x, _ in m.ITEMS)]))

    def test_gift_idea_comes_by_itself(self):
        self.bot.a.gift_every = 100
        self.bot.treats()
        self.bot.gift_due["An"] = 0
        self.assertEqual(self.write()[0]["type"], "gift_idea")

    def test_offers_first_and_tells_in_steps(self):
        self.bot.a.fun_every, self.bot.fun_due = 600, 0
        self.bot.state["fun"]["joke"] = [{"text": "bí mật chưa kể", "source": "s"}]
        out = self.bot.wait_events({})
        self.assertEqual((out["events"][0]["type"], out["you_offered"]), ("fun_offer", "joke"))
        self.assertNotIn("bí mật", json.dumps(out, ensure_ascii=False))
        self.assertTrue(self.write("<An> ừ kể đi")[0]["to_you"])
        self.assertEqual(self.bot.fun({"kind": "joke"})["text"], "bí mật chưa kể")
        self.assertNotIn("you_offered", self.bot.wait_events({}))
        with self.assertRaises(ValueError):
            self.bot.say({"text": "kể một lèo"})
        self.sent.clear()
        self.bot.tell({"lines": ["mở", "dẫn", "chốt"]})
        self.assertEqual(len(self.sent), 3)

    def test_quiz(self):
        self.bot.state["fun"]["quiz"] = [{"question": "Con gì nổ?", "answer": "Creeper"}]
        self.assertEqual(self.bot.fun({"kind": "quiz"})["answer"], "Creeper")
        with self.assertRaises(ValueError):
            self.bot.quiz_winner({"player": "An"})  # has not answered
        self.assertTrue(self.write("<An> creeper")[0]["to_you"])
        self.bot.quiz_winner({"player": "An"})
        self.assertIsNone(self.bot.quiz)
        self.bot.quiz = {"question": "q", "answer": "a", "until": 0, "players": set()}
        self.assertEqual(self.write()[0]["type"], "quiz_over")

    def test_only_jokes_with_a_real_post_are_kept(self):
        url = "https://www.reddit.com/r/dadjokes/comments/abc123/creeper/"
        reply = {"joke": [{"vi": "a", "source": url}, {"vi": "bịa"}, {"vi": "bịa", "source": "https://reddit.com/"}, "bịa"],
                 "fact": ["b", 5], "quiz": [{"question": "c"}]}
        path = os.path.join(self.bot.a.server, "reply")
        with open(path, "w") as f:
            json.dump(reply, f)
        self.bot.a.research_command = "cat " + path
        with self.assertRaises(ValueError):
            self.bot.fun({"kind": "joke"})
        self.bot.gather_job.join()
        self.bot.state["fun"]["joke"].sort(key=lambda x: list(m.TOPICS).index(x["topic"]))
        self.assertEqual(self.bot.state["fun"], {"joke": [{"text": "a", "source": url, "topic": x} for x in m.TOPICS],
                                                  "fact": ["b"], "quiz": []})
        self.assertEqual(self.bot.fun({"kind": "joke", "topic": "anime"})["text"], "a")
        self.assertEqual({x["topic"] for x in self.bot.state["fun"]["joke"]}, {"minecraft", "other"})
        self.assertIn("a", self.bot.state["fun_used"])

    def test_cause_of_damage(self):
        self.bot.a.vitals_every, self.bot.a.activity_every = 0.001, 0
        values, stamp = {"rin_hp": 20, "rin_fall": 500}, [40]

        def game(command):
            obj, out = command.split()[-1], None
            if command.endswith("HurtByTimestamp"):
                out = f"An has the following entity data: {stamp[0]}"
            elif obj in values and f"matches {values[obj]} " not in command and "scoreboard players" in command:
                out = f"An has {values[obj]} [{obj}]"
            if out:
                with open(self.log, "a") as f:
                    f.write(P + out + "\n")
        self.bot.send = game

        def after(**new):
            values.update(new)
            time.sleep(0.01)
            return self.bot.vitals()[0]["cause"]
        self.assertEqual(self.bot.vitals(), [])
        values.update(rin_hp=17)
        time.sleep(0.01)
        self.assertEqual(self.bot.vitals(), [])  # a scratch
        self.assertEqual(after(rin_hp=8, rin_fall=900), ["fell"])
        self.assertEqual(after(rin_hp=7), ["unknown"])
        stamp[0] = 700
        self.assertEqual(after(rin_hp=6), ["attacked by a mob or player"])
        stamp[0] = 801  # only the game forgetting the attacker
        self.assertEqual(after(rin_hp=5), ["unknown"])

    def test_promise_needs_a_search(self):
        with self.assertRaises(ValueError):
            self.bot.say({"text": "Hừm, để mình tìm mấy bé ngựa thuần hóa đã."})
        self.bot.say({"text": "Để mình yên coi!"[:12]})
        self.bot.answers.append({"type": "recall", "player": "An", "question": "q", "answer": "a"})
        self.bot.owed = 1
        self.bot.say({"text": "Chờ mình tìm chút nha."})

    def test_no_offer_on_top_of_a_question(self):
        self.bot.a.fun_every, self.bot.fun_due = 600, 0
        self.bot.state["fun"]["quiz"] = [{"question": "q", "answer": "a"}]
        self.write("<An> rin ơi ngựa đâu")
        self.assertEqual(self.bot.treats(), [])
        self.bot.player("An")["talked_at"] -= 100
        self.assertEqual(self.bot.treats()[0]["type"], "fun_offer")

    def test_quiz_answer_is_not_announced_twice(self):
        self.bot.quiz = {"question": "q", "answer": "Xương rồng.", "until": time.time() + 99, "players": set()}
        self.bot.say({"text": "Đáp án là xương rồng đó."})
        self.bot.quiz["until"] = 0
        self.assertEqual(self.write(), [])
        self.assertIsNone(self.bot.quiz)

    def test_lab_is_sandboxed(self):
        if not shutil.which("bwrap"):
            self.skipTest("no bubblewrap")
        d = self.bot.a.server
        with open(os.path.join(d, "server.properties"), "w") as f:
            f.write("rcon.password=hunter2")
        box = lab.Lab(self.bot.a)
        self.assertIn("joined", box.run_python({"code": "print(open('/mc/server/console.log').read())"}))
        for code in ("open('/mc/server/x','w')", "open('/etc/passwd')", "open('/home')",
                     "import socket; socket.create_connection(('1.1.1.1', 53), 3)"):
            self.assertIn("[error]", box.run_python({"code": code}), code)
        self.assertNotIn("hunter2", box.run_python({"code": "print(open('/mc/server/server.properties').read())"}))

    def test_xp(self):
        self.assertEqual(m.xp_total(33) - m.xp_total(29), 470)
        self.assertEqual([m.xp_total(n) for n in (16, 17, 31, 32)], [352, 394, 1507, 1628])

    def test_long_lines_are_split_between_words(self):
        text = "Second General là Tevus, canh giữ Burnt Palace. " * 4
        self.bot.say({"text": text})
        parts = [json.loads(c.split(" ", 2)[2])[1]["text"] for c in self.sent]
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(x) <= 110 for x in parts))
        self.assertEqual(" ".join(parts), text.strip())

    def test_sulk_must_be_spoken_and_returns_later(self):
        self.bot.since["An"] = 0
        self.assertTrue(self.bot.wait_events({})["speak_now"])
        self.bot.ignored["An"] = 3
        self.bot.since["An"] = time.time() - 600
        self.assertEqual(self.write(), [])
        self.bot.since["An"] = time.time() - 1000
        self.assertEqual(self.write()[0]["ignored_times"], 1)

    def test_join_knows_how_long_they_were_away(self):
        self.write("An left the game")
        self.bot.player("An")["left_at"] -= 330
        self.assertEqual(self.write("An joined the game")[0]["away_minutes"], 5)

    def test_research_reads_map_data(self):
        packs = os.path.join(self.bot.a.server, "world", "datapacks")
        os.makedirs(packs)
        with zipfile.ZipFile(os.path.join(packs, "p.zip"), "w") as z:
            z.writestr("data/x/functions/a.mcfunction", "say Arkangel lab\nsay other")
        self.bot.a.research_command = "cat"
        self.bot.research({"player": "An", "question": "có gì", "keywords": "arkangel"})
        self.bot.job.join()
        answer = self.write()[0]["answer"]
        self.assertIn("Arkangel lab", answer)
        self.assertNotIn("say other", answer)

    def test_only_online_players(self):
        for name in ("@a", "Bob", "An run op An"):
            with self.assertRaises(ValueError):
                self.bot.gift({"player": name, "kind": "item"})
        self.assertEqual(self.sent, [])

    def test_gift_name_and_cooldown(self):
        self.bot.gift({"player": "An", "kind": "food", "food_name": "a'} \\ \"b"})
        self.assertEqual(self.sent[0].count("'"), 2)
        with self.assertRaises(ValueError):
            self.bot.gift({"player": "An", "kind": "item"})

    def test_feel_and_memory(self):
        self.bot.feel({"player": "An", "change": 99})
        self.bot.remember({"player": "An", "note": "thích bánh"})
        with open(os.path.join(self.bot.a.state, "state.json")) as f:
            p = json.load(f)["players"]["An"]
        self.assertEqual((p["affection"], p["notes"]), (3, ["thích bánh"]))


if __name__ == "__main__":
    unittest.main()
