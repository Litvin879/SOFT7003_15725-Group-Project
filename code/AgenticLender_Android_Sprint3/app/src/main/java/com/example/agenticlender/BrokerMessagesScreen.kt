package com.example.agenticlender

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.firestore.DocumentSnapshot
import com.google.firebase.firestore.FieldValue
import com.google.firebase.firestore.FirebaseFirestore

// In-app notification and chat for the application currently being viewed.
@Composable
fun BrokerMessagesScreen(applicationId: String, borrowerName: String) {
    val user = FirebaseAuth.getInstance().currentUser ?: return
    val messagesRef = remember(applicationId) {
        FirebaseFirestore.getInstance().collection("application").document(applicationId).collection("messages")
    }
    var messages by remember(applicationId) { mutableStateOf<List<DocumentSnapshot>>(emptyList()) }
    var unreadCount by remember(applicationId) { mutableStateOf(0) }
    var chatOpen by remember(applicationId) { mutableStateOf(false) }
    var reply by remember(applicationId) { mutableStateOf("") }
    var sending by remember(applicationId) { mutableStateOf(false) }
    var loading by remember(applicationId) { mutableStateOf(true) }
    var notificationError by remember(applicationId) { mutableStateOf<String?>(null) }
    var chatError by remember(applicationId) { mutableStateOf<String?>(null) }
    var writeError by remember(applicationId) { mutableStateOf<String?>(null) }

    DisposableEffect(messagesRef) {
        val listener = messagesRef.whereEqualTo("from", "Broker")
            .whereEqualTo("readByBorrower", false).addSnapshotListener { snapshot, error ->
                notificationError = error?.localizedMessage
                if (error == null) unreadCount = snapshot?.size() ?: 0
            }
        onDispose { listener.remove() }
    }
    if (chatOpen) {
        DisposableEffect(messagesRef) {
            // Avoid repeatedly attempting a failed read receipt on every snapshot.
            val attempted = mutableSetOf<String>()
            loading = true
            val listener = messagesRef.orderBy("createdAt").addSnapshotListener { snapshot, error ->
                loading = false
                chatError = error?.localizedMessage
                if (error == null) {
                    messages = snapshot?.documents.orEmpty()
                    messages.filter {
                        it.getString("from") == "Broker" && it.getBoolean("readByBorrower") == false &&
                                !it.metadata.hasPendingWrites() && attempted.add(it.id)
                    }.forEach { message ->
                        message.reference.update("readByBorrower", true).addOnFailureListener {
                            writeError = "Could not mark message as read. Close and reopen chat to retry."
                        }
                    }
                }
            }
            onDispose { listener.remove() }
        }
    }
    Column(Modifier.fillMaxWidth()) {
        if (unreadCount > 0) {
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp)) {
                    Text("New broker message")
                    Text("$unreadCount unread message(s)")
                }
            }
        }
        notificationError?.let { Text("Could not load unread messages: $it", color = MaterialTheme.colorScheme.error) }
        Button(onClick = { chatOpen = !chatOpen; writeError = null }, modifier = Modifier.fillMaxWidth()) {
            Text(if (chatOpen) "Close Messages" else "Broker Messages ($unreadCount)")
        }
        if (chatOpen) {
            if (loading) CircularProgressIndicator()
            else if (messages.isEmpty() && chatError == null) Text("No messages yet.")
            chatError?.let { Text("Could not load messages: $it", color = MaterialTheme.colorScheme.error) }
            messages.forEach { message ->
                val mine = message.getString("from") == "Borrower"
                Column(Modifier.fillMaxWidth(), horizontalAlignment = if (mine) Alignment.End else Alignment.Start) {
                    Card(Modifier.fillMaxWidth(0.85f).padding(vertical = 4.dp),
                        colors = CardDefaults.cardColors(containerColor = if (mine)
                            MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant)) {
                        Column(Modifier.padding(12.dp)) {
                            Text(if (mine) "You" else message.getString("senderName") ?: "Your broker")
                            if (message.getString("type") == "info_request") Text("Information requested")
                            Text(message.getString("text") ?: "")
                            Text(message.getTimestamp("createdAt")?.toDate()?.let {
                                java.text.DateFormat.getDateTimeInstance().format(it)
                            } ?: "Sending...")
                        }
                    }
                }
            }
            OutlinedTextField(reply, { if (it.length <= 2000) reply = it },
                label = { Text("Write your reply") }, enabled = !sending, modifier = Modifier.fillMaxWidth())
            Button(onClick = {
                val clean = reply.trim()
                if (clean.isNotEmpty() && !sending) {
                    sending = true
                    writeError = null
                    messagesRef.add(mapOf(
                        "from" to "Borrower", "senderId" to user.uid,
                        "senderName" to borrowerName, "type" to "reply", "text" to clean,
                        "createdAt" to FieldValue.serverTimestamp(), "readByBorrower" to true
                    )).addOnSuccessListener { reply = ""; sending = false }
                        .addOnFailureListener { sending = false; writeError = it.localizedMessage ?: "Could not send reply." }
                }
            }, enabled = !sending && reply.isNotBlank(), modifier = Modifier.fillMaxWidth()) {
                Text(if (sending) "Sending..." else "Send Reply")
            }
        }
        writeError?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    }
}
