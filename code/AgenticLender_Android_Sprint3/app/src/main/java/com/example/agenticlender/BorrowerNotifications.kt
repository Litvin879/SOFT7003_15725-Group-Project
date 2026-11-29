package com.example.agenticlender

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import com.google.firebase.Timestamp
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.firestore.FirebaseFirestore
import com.google.firebase.firestore.ListenerRegistration

// Based on Daniel's AL-Mobile notification mockup; uses the existing Firebase SDK.
object BorrowerNotificationHelper {
    private const val BROKER = "broker_messages"
    private const val BANK = "bank_decisions"

    fun createChannels(context: Context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = context.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(BROKER, "Broker messages", NotificationManager.IMPORTANCE_HIGH))
            manager.createNotificationChannel(NotificationChannel(BANK, "Bank decisions", NotificationManager.IMPORTANCE_HIGH))
        }
    }

    fun show(context: Context, key: String, isBroker: Boolean, title: String): Boolean {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return false
        val manager = context.getSystemService(NotificationManager::class.java)
        if (!manager.areNotificationsEnabled()) return false
        val channel = if (isBroker) BROKER else BANK
        if (Build.VERSION.SDK_INT >= 26 && manager.getNotificationChannel(channel)?.importance == NotificationManager.IMPORTANCE_NONE) return false
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val pending = PendingIntent.getActivity(context, 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val builder = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(context, channel) else Notification.Builder(context)
        // Avoid exposing private mortgage details or message text on the lock screen.
        val notification = builder.setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title).setContentText("Open Agentic Lender to view your application.")
            .setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(pending)
            .setAutoCancel(true).setOnlyAlertOnce(true).build()
        return try {
            manager.notify(key, 0, notification)
            true
        } catch (error: SecurityException) {
            Log.w("BorrowerUpdates", "Notification permission unavailable", error)
            false
        }
    }
}

// Installed only after a verified borrower profile. All listeners stop with the activity or sign-out.
@Composable
fun BorrowerNotificationWatcher(activity: ComponentActivity, uid: String) {
    DisposableEffect(activity, uid) {
        val watcher = BorrowerUpdatesWatcher(activity.applicationContext, uid)
        activity.lifecycle.addObserver(watcher)
        onDispose {
            activity.lifecycle.removeObserver(watcher)
            watcher.stop()
        }
    }
}

private class BorrowerUpdatesWatcher(private val context: Context, private val uid: String) : DefaultLifecycleObserver {
    private val db = FirebaseFirestore.getInstance()
    private val prefs = context.getSharedPreferences("al_notified", Context.MODE_PRIVATE)
    private var applications: ListenerRegistration? = null
    private val messages = mutableMapOf<String, ListenerRegistration>()
    private var generation = 0

    override fun onStart(owner: LifecycleOwner) {
        if (applications != null) return
        val session = ++generation
        applications = db.collection("application").whereEqualTo("borrowerID", uid)
            .addSnapshotListener { snapshot, error ->
                if (!active(session)) return@addSnapshotListener
                if (error != null) {
                    Log.w("BorrowerUpdates", "Application listener failed", error)
                    return@addSnapshotListener
                }
                val docs = snapshot?.documents ?: return@addSnapshotListener
                val ids = docs.map { it.id }.toSet()
                (messages.keys - ids).forEach { messages.remove(it)?.remove() }
                docs.forEach { doc ->
                    if (doc.id !in messages) watchMessages(doc.id, session)
                    // Decisions are keyed by bank officer, not by bank name.
                    val decisions = doc.get("decisions") as? Map<*, *> ?: emptyMap<Any, Any>()
                    decisions.forEach decisionLoop@{ (officer, raw) ->
                        val decision = raw as? Map<*, *> ?: return@decisionLoop
                        val outcome = decision["decision"] as? String ?: return@decisionLoop
                        if (outcome != "approved" && outcome != "declined") return@decisionLoop
                        val stamp = decision["decidedAt"] as? Timestamp ?: return@decisionLoop
                        val key = "$uid/decision/${doc.id}/$officer/$outcome/${stamp.seconds}/${stamp.nanoseconds}"
                        val bank = (decision["bankName"] as? String)?.takeIf { it.isNotBlank() } ?: "A bank"
                        notifyOnce(key, false, if (outcome == "approved") "$bank accepted your application" else "$bank declined your application")
                    }
                }
            }
    }

    private fun active(session: Int) = generation == session && FirebaseAuth.getInstance().currentUser?.uid == uid

    private fun watchMessages(applicationId: String, session: Int) {
        messages[applicationId] = db.collection("application").document(applicationId).collection("messages")
            .whereEqualTo("from", "Broker").whereEqualTo("readByBorrower", false)
            .addSnapshotListener { snapshot, error ->
                if (!active(session) || applicationId !in messages) return@addSnapshotListener
                if (error != null) {
                    Log.w("BorrowerUpdates", "Message listener failed", error)
                    return@addSnapshotListener
                }
                snapshot?.documents.orEmpty().forEach { doc ->
                    val title = if (doc.getString("type") == "info_request") "Your broker needs more information" else "New message from your broker"
                    notifyOnce("$uid/message/$applicationId/${doc.id}", true, title)
                }
            }
    }

    private fun notifyOnce(key: String, broker: Boolean, title: String) {
        if (!prefs.getBoolean(key, false) && BorrowerNotificationHelper.show(context, key, broker, title)) {
            prefs.edit().putBoolean(key, true).apply()
        }
    }

    override fun onStop(owner: LifecycleOwner) = stop()

    fun stop() {
        generation++
        applications?.remove()
        applications = null
        messages.values.forEach { it.remove() }
        messages.clear()
    }
}
