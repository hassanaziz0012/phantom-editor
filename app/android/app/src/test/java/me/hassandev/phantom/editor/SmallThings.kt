package me.hassandev.phantom.editor

import java.time.ZoneOffset
import java.time.ZonedDateTime
import me.hassandev.phantom.editor.data.Drafts
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Line
import me.hassandev.phantom.editor.data.Script
import me.hassandev.phantom.editor.net.Code
import me.hassandev.phantom.editor.net.hmac
import me.hassandev.phantom.editor.net.isTailscale
import me.hassandev.phantom.editor.net.unhex
import me.hassandev.phantom.editor.ui.CutsDraft
import me.hassandev.phantom.editor.ui.plain
import me.hassandev.phantom.editor.ui.words
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** What has to be the same as on the PC, with the cases its own tests use (app/native/src). */
class SmallThings {
    @Before fun noon() { Fmt.now = { ZonedDateTime.of(2027, 1, 1, 12, 0, 0, 0, ZoneOffset.ofHours(5)) } }

    @Test fun signs() {
        assertEquals("5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843", hmac("Jefe".toByteArray(), "what do ya want for nothing?"))
        assertEquals(listOf<Byte>(0, -1, 16), "00ff10".unhex().toList())
    }

    @Test fun a_code_says_where_the_pc_is() {
        // 100.101.102.103 and the secret 0x2a12345678, as the PC spells them
        val letters = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"; val ip = (100L shl 24) or (101L shl 16) or (102L shl 8) or 103L; var n = ((ip and 0x3fffff) shl 38) or 0x2a12345678L; val t = StringBuilder(); repeat(12) { t.insert(0, letters[(n and 31).toInt()]); n = n ushr 5 }
        val c = Code.of(t.chunked(4).joinToString("-"))!!; assertEquals("100.101.102.103:8766", c.address); assertEquals(t.drop(4).toString(), c.secret)
        assertEquals(c.address, Code.of(" " + t.toString().lowercase().replace('0', 'o').replace('1', 'l'))!!.address)
        assertNull(Code.of("ABCD-EFGH")); assertNull(Code.of(""))
    }

    @Test fun only_tailscale() { assertTrue(isTailscale("100.64.0.1") && isTailscale("100.127.255.254")); listOf("100.128.0.1", "192.168.1.5", "100.100.1", "example.com", "100.64.0.1.evil.com", "100.64.0.999").forEach { assertFalse(it, isTailscale(it)) } }

    @Test fun times() {
        assertEquals("2:05", Fmt.clock(125.9)); assertEquals("1:02:05.5", Fmt.clock(3725.5, true)); assertEquals("–", Fmt.clock(null)); assertEquals(3725.5, Fmt.seconds("1:02:05.5")!!, 0.0); assertEquals(125.0, Fmt.seconds("125")!!, 0.0); assertNull(Fmt.seconds("2:75")); assertNull(Fmt.seconds("soon"))
        assertEquals("today 22:30", Fmt.whenIs("2027-01-01T22:30")); assertEquals("tomorrow 00:00", Fmt.whenIs("2027-01-01T19:00+00:00")); assertEquals("Mon 22:30", Fmt.whenIs(Fmt.pubDate("2027-01-04"))); assertEquals("Tue 6 May 2031 20:00", Fmt.times("{2031-05-06T20:00}"))
        assertEquals("5 min ago", Fmt.ago("2027-01-01T11:55")); assertEquals("in 3 days", Fmt.ago("2027-01-04T12:00"))
    }

    @Test fun numbers() {
        assertEquals("+10%" to false, Fmt.change(110.0, 100.0)); assertEquals("−10%" to true, Fmt.change(90.0, 100.0)); assertEquals("−0.5 pts" to true, Fmt.change(4.1, 4.6, true)); assertNull(Fmt.change(5.0, 0.0)); assertEquals("same" to false, Fmt.change(5.0, 5.0))
        assertEquals("123K", Fmt.big(123456.0)); assertEquals("−98,765", Fmt.big(-98765.0)); assertEquals("1 Short", Fmt.plural(1, "Short")); assertEquals("2 Shorts", Fmt.plural(2, "Short"))
    }

    @Test fun words_like_a_shell() {
        assertEquals(listOf("a", "b c", "d e", "f g"), words("a \"b c\" 'd e' f\\ g")); assertEquals(listOf("--x", ""), words("--x \"\"")); assertNull(words("\"a")); assertEquals(listOf("a\"b"), words("\"a\\\"b\"")); assertEquals(emptyList<String>(), words("  "))
    }
    @Test fun output_without_colours() = assertEquals("ok\n30%\ndone", plain("\u001b[32mok\u001b[0m\r\n10%\r20%\r30%\ndone"))

    @Test fun chapters() {
        assertEquals("""[{"timestamp":"00:00","topic":"Intro"},{"timestamp":"1:24","topic":"The one change"}]""", Drafts.chapters("00:00 Intro\n\n 1:24  The one change ").getOrThrow().toString())
        assertTrue(Drafts.chapters("Intro").exceptionOrNull()!!.message!!.contains("needs a time and a name"))
    }
    @Test fun cuts() { assertEquals(10.0, CutsDraft.check("2:05" to "2:15", 500.0).getOrThrow().let { it.end - it.start }, 0.0); assertTrue(CutsDraft.check("2:15" to "2:05", 500.0).isFailure); assertTrue(CutsDraft.check("9:00" to "9:05", 500.0).isFailure); assertTrue(CutsDraft.check("" to "", 500.0).isFailure) }

    @Test fun script_in_lines() {
        val l = Script.lines("# Hook\n\nEveryone gets **this** wrong. Here's the thirty second [version](https://a.b), then\nthe proof. Dr. Who said so.\n\n---\n- One thing\n  - below it\n1. First\n[LIKE / SUBSCRIBE]\n")
        assertEquals(listOf("Hook", "Everyone gets this wrong.", "Here's the thirty second version, then the proof.", "Dr. Who said so.", "One thing", "below it", "First", "LIKE / SUBSCRIBE"), l.map { it.text })
        assertEquals(listOf(Line.Kind.Heading, Line.Kind.Words, Line.Kind.Words, Line.Kind.Words, Line.Kind.Words, Line.Kind.Words, Line.Kind.Point, Line.Kind.Marker), l.map { it.kind }); assertEquals("1", l[6].lead); assertEquals("•", l[4].lead); assertTrue(l[2].near && !l[1].near)
        assertTrue(Script.lines("").isEmpty())
    }
}
