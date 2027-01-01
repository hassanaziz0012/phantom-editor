package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Command
import me.hassandev.phantom.editor.data.Question

/** Split like a shell would: quotes keep words together. Nothing when a quote isn't closed. */
fun words(s: String): List<String>? {
    val out = mutableListOf<String>(); val cur = StringBuilder(); var q: Char? = null; var any = false; var i = 0
    while (i < s.length) {
        val x = s[i]; val next = s.getOrNull(i + 1)
        when {
            q != null && x == q -> q = null
            q == '"' && x == '\\' && (next == '"' || next == '\\') -> { cur.append(next); i++ }
            q != null -> cur.append(x)
            x == '"' || x == '\'' -> { q = x; any = true }
            x == '\\' && next != null -> { cur.append(next); i++ }
            x.isWhitespace() -> { if (cur.isNotEmpty() || any) { out += cur.toString(); cur.clear() }; any = false }
            else -> cur.append(x)
        }
        i++
    }
    if (cur.isNotEmpty() || any) out += cur.toString(); return if (q != null) null else out
}

@Composable
fun CommandsPage() {
    val store = store; val data by store.commands.live(); var q by rememberSaveable { mutableStateOf("") }; var open by remember { mutableStateOf<Command?>(null) }
    Page("All commands") { end ->
        val all = data?.commands ?: return@Page Missing(store.commands); val w = q.lowercase().split(' ').filter { it.isNotEmpty() }; val hits = all.filter { c -> w.all { it in "${c.full} ${c.usage}".lowercase() } }
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = end)) {
            item { Find(q, "Search commands") { q = it } }
            if (hits.isEmpty()) item { Nothing(R.drawable.i_commands, "No command matches") }
            hits.groupBy { it.group }.forEach { (g, l) ->
                item("g$g") { Head(g.ifEmpty { "general" }.replaceFirstChar { it.uppercase() }) }
                itemsIndexed(l, key = { _, c -> c.full }) { i, c ->
                    Card(Modifier.padding(bottom = 3.dp), part(i, l.size), pad = PaddingValues(horizontal = 16.dp, vertical = 12.dp), onClick = { open = c }) {
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) { Text(c.name, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium); val t = if (c.publishes) "publishes" else if (c.interactive) "needs a terminal" else ""; if (t.isNotEmpty()) Dim(t, style = MaterialTheme.typography.labelMedium) }
                        if (c.usage.isNotEmpty()) Dim(c.usage, style = MaterialTheme.typography.bodySmall, lines = 1)
                    }
                }
            }
        }
    }
    open?.let { c -> Run(c) { open = null } }
}

@Composable
private fun Run(c: Command, close: () -> Unit) {
    val store = store; val nav = LocalNav.current; val scope = rememberCoroutineScope(); var t by rememberSaveable(c.full) { mutableStateOf("") }; var busy by remember { mutableStateOf(false) }; val argv = words(t); val can = argv != null && (!c.needs || argv.isNotEmpty())
    fun run() {
        if (!can || busy) return; val line = "phantom ${c.full} $t".trim()
        val go: () -> Unit = { busy = true; store.scope.launch { val j = store.start(buildJsonObject { put("type", "command"); put("argv", JsonArray((c.full.split(' ') + argv!!).map(::JsonPrimitive))); put("title", line.removePrefix("phantom ")) }, true); busy = false; if (j != null) { close(); nav.go("/jobs/${j.id}") } } }
        if (c.publishes && argv!!.none { it == "--dry-run" || it == "--help" }) store.question.value = Question("This goes public", "Other people will see the result of this command.", listOf(line), "Run and publish", then = go) else go()
    }
    Sheet(close) {
        Text("phantom ${c.full}", style = MaterialTheme.typography.headlineSmallEmphasized)
        Text(c.usage.ifEmpty { "Takes no options." }, Modifier.heightIn(max = 220.dp).verticalScroll(rememberScrollState()), MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace))
        if (c.interactive) Dim("This one asks things while it runs, so it needs a terminal on the PC.")
        else {
            TextField(t, { t = it }, Modifier.fillMaxWidth(), label = { Text(if (c.needs) "What to run it on" else "Options, if any") }, shape = FieldShape, colors = fieldColors(), isError = argv == null, supportingText = { Text(if (argv == null) "A quote isn't closed" else "Put names with spaces in quotes") }, textStyle = MaterialTheme.typography.bodyLarge.copy(fontFamily = FontFamily.Monospace), keyboardOptions = KeyboardOptions(KeyboardCapitalization.None, false, KeyboardType.Ascii, ImeAction.Go), keyboardActions = KeyboardActions { run() })
            Btn(if (busy) "Starting" else "Run on the PC", Modifier.fillMaxWidth(), Kind.Go, R.drawable.i_play, can && !busy, true, ::run)
        }
    }
}
