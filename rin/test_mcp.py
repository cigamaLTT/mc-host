import json
import os
import tempfile
import unittest

import mcp_server as m

P = "[10:00:00] [Server thread/INFO]: "


class Tests(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.log = os.path.join(d, "console.log")
        with open(self.log, "w") as f:
            f.write(P + "An joined the game\n" + P + "<An> rin old message\n")
        self.bot = m.Bot(m.options(["--server", d, "--state", d, "--wait", "0", "--join-delay", "0"]))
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
        self.assertEqual([e["type"] for e in events], ["chat", "death", "advancement"])

    def test_chat_cannot_fake_events(self):
        self.assertEqual(self.write("<An> Bob joined the game"), [])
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

    def test_refusal_stays_in_character(self):
        for text in ("Xin lỗi, tôi không thể hỗ trợ yêu cầu này.", "I'm sorry, I can't help with that."):
            self.bot.say({"text": text})
            self.assertTrue(any(h in self.sent[-1] for h in m.HUFFS), self.sent[-1])
        self.bot.say({"text": "Mình không thèm giúp đâu... đưa đây!"})
        self.assertIn("đưa đây", self.sent[-1])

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
