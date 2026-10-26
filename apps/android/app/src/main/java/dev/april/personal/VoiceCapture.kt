package dev.april.personal

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Foreground, user-started, bounded microphone capture. No boot/background recording. */
class VoiceCapture {
    @Volatile private var active = false
    private var thread: Thread? = null
    private var recorder: AudioRecord? = null
    private val data = ByteArrayOutputStream()
    @Synchronized fun start() {
        check(!active) { "Recording is already active" }
        val minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        check(minimum > 0) { "16 kHz recording is unavailable" }
        val record = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, 16000,
            AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(minimum, 4096))
        check(record.state == AudioRecord.STATE_INITIALIZED) { "Microphone could not initialize" }
        recorder = record; data.reset(); active = true; record.startRecording()
        thread = Thread {
            val buffer = ByteArray(4096)
            try {
                while (active && data.size() < 960000) {
                    val count = record.read(buffer, 0, minOf(buffer.size, 960000-data.size()))
                    if (count <= 0) break
                    synchronized(data) { data.write(buffer, 0, count) }
                }
            } finally {
                active = false
                try { record.stop() } catch (_: IllegalStateException) { }
                record.release()
            }
        }.apply { name = "april-push-to-talk"; start() }
    }
    @Synchronized fun stop(): ByteArray {
        active = false
        try { recorder?.stop() } catch (_: IllegalStateException) { }
        thread?.join(1500)
        check(thread?.isAlive != true) { "Microphone did not stop safely" }
        recorder = null; thread = null
        val pcm = synchronized(data) { data.toByteArray() }
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        header.put("RIFF".toByteArray()).putInt(36+pcm.size).put("WAVEfmt ".toByteArray()).putInt(16)
        header.putShort(1.toShort()).putShort(1.toShort()).putInt(16000).putInt(32000)
        header.putShort(2.toShort()).putShort(16.toShort()).put("data".toByteArray()).putInt(pcm.size)
        return header.array()+pcm
    }
}
