package dev.april.personal

import android.Manifest
import android.app.KeyguardManager
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.tts.TextToSpeech
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.util.Locale

class MainActivity : ComponentActivity() {
    private val capture = VoiceCapture()
    private var recording by mutableStateOf(false)
    private var speaker: TextToSpeech? = null
    private var afterUnlock: (() -> Unit)? = null
    private val unlock = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val action = afterUnlock; afterUnlock = null
        if (result.resultCode == RESULT_OK) action?.invoke()
    }
    private val microphone = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        speaker = TextToSpeech(this) { state -> if (state == TextToSpeech.SUCCESS) speaker?.language = Locale.UK }
        val vault = TokenVault(this)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                Surface(Modifier.fillMaxSize()) {
                    val scope = rememberCoroutineScope()
                    var server by remember { mutableStateOf(vault.server()) }
                    var token by remember { mutableStateOf(vault.read()) }
                    var invite by remember { mutableStateOf("") }
                    var message by remember { mutableStateOf("") }
                    var transcript by remember { mutableStateOf("") }
                    var conversation by remember { mutableStateOf<String?>(null) }
                    var status by remember { mutableStateOf("Keep Tailscale connected. Preview: foreground voice only.") }
                    var tab by remember { mutableStateOf("Talk") }
                    var busy by remember { mutableStateOf(false) }
                    var speak by remember { mutableStateOf(false) }
                    var devices by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
                    var tasks by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
                    var details by remember { mutableStateOf("") }
                    var approval by remember { mutableStateOf<JSONObject?>(null) }
                    fun job(block: suspend () -> Unit) {
                        scope.launch {
                            busy = true
                            try { block() } catch (e: Exception) { status = e.message ?: "Operation failed" }
                            finally { busy = false }
                        }
                    }
                    fun api() = Api(server, token)
                    Column(Modifier.fillMaxSize().padding(20.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("APRIL", style = MaterialTheme.typography.headlineLarge)
                        Text(status)
                        if (token.isEmpty()) {
                            OutlinedTextField(server, { server = it }, label = { Text("Private HTTPS .ts.net server") }, modifier = Modifier.fillMaxWidth())
                            OutlinedTextField(invite, { invite = it }, label = { Text("One-time CONTROLLER invitation") }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                            Button(enabled = !busy, onClick = { job {
                                val result = Api(server).call("/v1/enroll", "POST", JSONObject().put("invitation", invite).put("name", "APRIL Android"))
                                check(result.getString("role") == "controller") { "Wrong invitation role; revoke this enrollment" }
                                token = result.getString("token"); vault.save(token); vault.saveServer(server); invite = ""
                                status = "Paired. Server signing key: " + result.getString("server_public_key")
                            } }) { Text("Connect") }
                        } else {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                listOf("Talk", "Devices", "Tasks").forEach { name -> TextButton(onClick = { tab = name }) { Text(name) } }
                            }
                            Row { TextButton(onClick = { tab = "Memory" }) { Text("Memory") }; TextButton(onClick = { tab = "Usage" }) { Text("Usage") }
                                TextButton(onClick = { vault.clear(); token = ""; transcript = ""; speaker?.stop() }) { Text("Disconnect") } }
                            when (tab) {
                                "Talk" -> {
                                    Text(transcript)
                                    OutlinedTextField(message, { message = it }, label = { Text("Message / review transcript") }, minLines = 3, modifier = Modifier.fillMaxWidth())
                                    Button(enabled = !busy, onClick = { job {
                                        val text = message.trim(); require(text.isNotEmpty())
                                        transcript += "\nYou: $text\n"
                                        val payload = JSONObject().put("message", text).put("mode", "standard")
                                        conversation?.let { payload.put("conversation_id", it) }
                                        val result = api().call("/core/chat", "POST", payload).getJSONObject("result")
                                        val reply = result.getString("final_message")
                                        conversation = result.optString("conversation_id").takeIf { it.isNotBlank() && it != "null" }
                                        transcript += "APRIL: $reply\n"; message = ""; status = "Check Tasks for proposals; a reply is not execution evidence."
                                        if (speak) {
                                            val localVoice = speaker?.voices?.firstOrNull { !it.isNetworkConnectionRequired && it.locale.language == "en" }
                                            if (localVoice != null) { speaker?.voice = localVoice; speaker?.speak(reply, TextToSpeech.QUEUE_FLUSH, null, "april-reply") }
                                            else status = "Install an offline English text-to-speech voice in your phone settings."
                                        }
                                    } }) { Text("Send") }
                                    Button(enabled = !busy, onClick = {
                                        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                                            microphone.launch(Manifest.permission.RECORD_AUDIO); status = "Grant microphone access, then press Record again."
                                        } else if (!recording) {
                                            try { speaker?.stop(); capture.start(); recording = true; status = "Recording. Tap Stop. Automatically bounded to 30 seconds." }
                                            catch (e: Exception) { status = e.message ?: "Microphone unavailable" }
                                        } else { recording = false; job {
                                            val audio = withContext(Dispatchers.IO) { capture.stop() }
                                            message = api().call("/v1/voice/transcribe", "POST", audio = audio).getString("text")
                                            status = "Review the transcript and press Send."
                                        } }
                                    }) { Text(if (recording) "Stop and transcribe" else "Record voice") }
                                    Row { Switch(speak, { speak = it }); Text("Speak replies") }
                                    TextButton(onClick = { speaker?.stop() }) { Text("Stop speaking") }
                                }
                                "Devices" -> {
                                    Button(onClick = { job { val rows = api().call("/v1/devices").getJSONArray("devices"); devices = (0 until rows.length()).map { rows.getJSONObject(it) } } }) { Text("Refresh devices") }
                                    devices.forEach { device ->
                                        Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp)) {
                                            Text(device.toString(2))
                                            if (device.optString("role") == "worker" && !device.optBoolean("revoked")) Button(onClick = { job {
                                                api().call("/v1/tasks", "POST", JSONObject().put("device_id", device.getString("id")).put("capability", "system.info").put("arguments", JSONObject()))
                                                status = "Task created. Open Tasks, refresh, and approve."
                                            } }) { Text("Request system information") }
                                        } }
                                    }
                                }
                                "Tasks" -> {
                                    Button(onClick = { job { val rows = api().call("/v1/tasks").getJSONArray("tasks"); tasks = (0 until rows.length()).map { rows.getJSONObject(it) } } }) { Text("Refresh tasks") }
                                    Button(onClick = { job { api().call("/v1/emergency-stop", "POST"); status = "Dispatch stopped; running actions may finish. Resume from the server console." } }) { Text("Emergency stop") }
                                    tasks.forEach { task -> Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp)) {
                                        Text(task.toString(2))
                                        if (task.getString("state") == "awaiting_approval") Button(onClick = { approval = task }) { Text("Review exact action") }
                                        if (task.getString("state") in listOf("awaiting_approval", "ready", "dispatched", "running")) TextButton(onClick = { job { api().call("/v1/tasks/${task.getString("id")}/cancel", "POST"); status = "Cancellation requested; refresh for evidence." } }) { Text("Cancel") }
                                    } } }
                                }
                                "Memory" -> {
                                    OutlinedTextField(message, { message = it }, label = { Text("Search memory") })
                                    Button(onClick = { job { details = api().call("/core/memory/search?q=" + java.net.URLEncoder.encode(message, "UTF-8")).toString(2) } }) { Text("Search") }
                                    Text(details)
                                }
                                "Usage" -> { Button(onClick = { job { details = api().call("/v1/usage").toString(2) } }) { Text("Refresh quota") }; Text(details); Text("Background push, wake-word, arbitrary shell and unrestricted device control are not enabled.") }
                            }
                        }
                    }
                    approval?.let { task -> AlertDialog(onDismissRequest = { approval = null }, title = { Text("Approve this exact action?") },
                        text = { Text(task.getJSONObject("action").toString(2) + "\nSHA256: " + task.getString("digest")) },
                        dismissButton = { TextButton(onClick = { approval = null }) { Text("Cancel") } },
                        confirmButton = { Button(onClick = {
                            val manager = getSystemService(KEYGUARD_SERVICE) as KeyguardManager
                            if (!manager.isDeviceSecure) { status = "Set a phone PIN/password before approving actions."; approval = null }
                            else {
                                val id = task.getString("id"); val digest = task.getString("digest"); approval = null
                                afterUnlock = { job { api().call("/v1/tasks/$id/approve", "POST", JSONObject().put("action_digest", digest)); status = "Approved, not completed. Refresh Tasks for execution evidence." } }
                                unlock.launch(manager.createConfirmDeviceCredentialIntent("APRIL approval", "Unlock to approve the exact displayed action"))
                            }
                        }) { Text("Unlock and approve") } }) }
                }
            }
        }
    }
    override fun onStop() { super.onStop(); recording = false; try { capture.stop() } catch (_: Exception) { }; speaker?.stop() }
    override fun onDestroy() { afterUnlock = null; speaker?.shutdown(); super.onDestroy() }
}
