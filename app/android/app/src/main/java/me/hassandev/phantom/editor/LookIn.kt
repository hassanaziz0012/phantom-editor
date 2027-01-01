package me.hassandev.phantom.editor

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ProcessLifecycleOwner
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.a
import me.hassandev.phantom.editor.data.b
import me.hassandev.phantom.editor.data.f
import me.hassandev.phantom.editor.data.s
import me.hassandev.phantom.editor.net.Fail

/**
 * Asks the PC every 15 minutes whether there's news, and shows it. There's no server in between that could push it, and a
 * connection that stays open would eat the battery. Off until he turns it on in Settings.
 */
class LookIn : JobService() {
    private var work: Job? = null

    override fun onStartJob(params: JobParameters): Boolean {
        val store = phantom.store
        if (store.pc.value == null || !store.settings.notify.value) { plan(this, false); return false }
        // While the app is open it says these things itself
        if (ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return false
        work = CoroutineScope(Dispatchers.Main).launch {
            try { look(this@LookIn, store) } catch (_: Fail) { } // the PC is off, or Tailscale is: next time
            jobFinished(params, false)
        }
        return true
    }
    override fun onStopJob(params: JobParameters): Boolean { work?.cancel(); return false }

    companion object {
        private const val ID = 1
        private const val NEWS = "news"

        fun plan(c: Context, on: Boolean) {
            val s = c.getSystemService(JobScheduler::class.java)
            if (!on) return s.cancel(ID)
            s.schedule(
                JobInfo.Builder(ID, ComponentName(c, LookIn::class.java)).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPeriodic(15 * 60_000L).setPersisted(true).build(),
            )
        }

        suspend fun look(c: Context, store: Store) {
            val set = store.settings
            store.link.hello()
            val r = store.link.ask("GET", "/api/phone/notices?after=${set.toldUntil}")
            val first = set.toldUntil == 0.0
            r.f("now")?.let { set.toldUntil = it }
            if (first || r.b("in_use") && !set.notifyAlways.value) return // he's at the PC and sees it there
            show(c, r.a("notices").map { Triple(it.s("title"), it.s("body"), it.s("route")) })
        }

        fun show(c: Context, news: List<Triple<String, String, String>>) {
            if (c.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
            val m = c.getSystemService(NotificationManager::class.java)
            m.createNotificationChannel(NotificationChannel(NEWS, "What needs you, and finished jobs", NotificationManager.IMPORTANCE_DEFAULT))
            news.forEach { (title, body, route) ->
                val tag = route.ifEmpty { title }
                val open = PendingIntent.getActivity(
                    c, tag.hashCode(), Intent(c, MainActivity::class.java).putExtra(MainActivity.ROUTE, route).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
                )
                m.notify(
                    tag, 1,
                    Notification.Builder(c, NEWS).setSmallIcon(R.drawable.ic_notification).setContentTitle(title).setContentText(body)
                        .setStyle(Notification.BigTextStyle().bigText(body)).setContentIntent(open).setAutoCancel(true).build(),
                )
            }
        }
    }
}
