package com.avelincode.app.ai

import com.avelincode.app.data.ChatMessage
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicBoolean

class LlmClient {

    data class StreamResult(
        val text: String,
        val ttftMs: Long,
        val totalMs: Long,
        val cancelled: Boolean,
    )

    fun listModels(cfg: ProviderConfig): List<String> {
        return if (cfg.protocol == "gemini") {
            listGeminiModels(cfg)
        } else {
            listOpenAiModels(cfg)
        }
    }

    private fun listOpenAiModels(cfg: ProviderConfig): List<String> {
        val conn = openConn("${cfg.baseUrl.trimEnd('/')}/models", "GET", cfg.apiKey)
        try {
            val code = conn.responseCode
            val body = readBody(conn, code)
            if (code !in 200..299) throw IllegalStateException("HTTP $code: ${body.take(200)}")
            val obj = JSONObject(body)
            val data = obj.optJSONArray("data") ?: return emptyList()
            val out = mutableListOf<String>()
            if (cfg.id == ProviderStore.ID_VPS) out.add("auto")
            for (i in 0 until data.length()) {
                val id = data.optJSONObject(i)?.optString("id", "")?.trim() ?: ""
                if (id.isNotEmpty() && id !in out) out.add(id)
            }
            return out
        } finally {
            conn.disconnect()
        }
    }

    private fun listGeminiModels(cfg: ProviderConfig): List<String> {
        if (cfg.apiKey.isBlank()) throw IllegalStateException("Gemini API key is required.")
        val url = "${cfg.baseUrl.trimEnd('/')}/models?key=${cfg.apiKey}&pageSize=100"
        val conn = openConn(url, "GET", "")
        try {
            val code = conn.responseCode
            val body = readBody(conn, code)
            if (code !in 200..299) throw IllegalStateException("HTTP $code: ${body.take(200)}")
            val models = JSONObject(body).optJSONArray("models") ?: return emptyList()
            val out = mutableListOf<String>()
            for (i in 0 until models.length()) {
                val m = models.optJSONObject(i) ?: continue
                val methods = m.optJSONArray("supportedGenerationMethods")
                var supportsGen = false
                if (methods != null) {
                    for (j in 0 until methods.length()) {
                        if (methods.optString(j) == "generateContent") supportsGen = true
                    }
                }
                if (supportsGen) {
                    val id = m.optString("name", "").removePrefix("models/").trim()
                    if (id.isNotEmpty()) out.add(id)
                }
            }
            return out
        } finally {
            conn.disconnect()
        }
    }

    fun streamChat(
        cfg: ProviderConfig,
        systemPrompt: String,
        history: List<ChatMessage>,
        cancelFlag: AtomicBoolean,
        onDelta: (String) -> Unit,
        onTtft: ((Long) -> Unit)? = null,
    ): StreamResult {
        return if (cfg.protocol == "gemini") {
            streamGemini(cfg, systemPrompt, history, cancelFlag, onDelta, onTtft)
        } else {
            streamOpenAi(cfg, systemPrompt, history, cancelFlag, onDelta, onTtft)
        }
    }

    private fun streamOpenAi(
        cfg: ProviderConfig,
        systemPrompt: String,
        history: List<ChatMessage>,
        cancelFlag: AtomicBoolean,
        onDelta: (String) -> Unit,
        onTtft: ((Long) -> Unit)?,
    ): StreamResult {
        val msgs = JSONArray()
        if (systemPrompt.isNotBlank()) {
            msgs.put(JSONObject().put("role", "system").put("content", systemPrompt))
        }
        history.takeLast(24).forEach { m ->
            msgs.put(JSONObject().put("role", m.role).put("content", m.content))
        }
        val payload = JSONObject()
            .put("model", cfg.activeModel.ifBlank { "auto" })
            .put("stream", true)
            .put("temperature", 0.3)
            .put("messages", msgs)

        val t0 = System.currentTimeMillis()
        var ttft = 0L
        val full = StringBuilder()

        val conn = openConn("${cfg.baseUrl.trimEnd('/')}/chat/completions", "POST", cfg.apiKey)
        try {
            OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { it.write(payload.toString()) }
            val code = conn.responseCode
            if (code !in 200..299) {
                val err = readBody(conn, code)
                throw IllegalStateException("HTTP $code: ${err.take(260)}")
            }
            BufferedReader(InputStreamReader(conn.inputStream, Charsets.UTF_8)).use { reader ->
                while (true) {
                    if (cancelFlag.get()) {
                        return StreamResult(full.toString(), ttft, System.currentTimeMillis() - t0, true)
                    }
                    val line = reader.readLine() ?: break
                    if (!line.startsWith("data:")) continue
                    val data = line.substring(5).trim()
                    if (data == "[DONE]") break
                    if (data.isEmpty()) continue
                    val chunk = try { JSONObject(data) } catch (_: Exception) { continue }
                    if (chunk.has("error")) {
                        val errObj = chunk.opt("error")
                        val msg = if (errObj is JSONObject) errObj.optString("message", errObj.toString()) else errObj.toString()
                        throw IllegalStateException(msg)
                    }
                    val choices = chunk.optJSONArray("choices") ?: continue
                    if (choices.length() == 0) continue
                    val delta = choices.optJSONObject(0)?.optJSONObject("delta") ?: continue
                    val text = delta.optString("content", "")
                    if (text.isNotEmpty()) {
                        if (ttft == 0L) {
                            ttft = System.currentTimeMillis() - t0
                            onTtft?.invoke(ttft)
                        }
                        full.append(text)
                        onDelta(text)
                    }
                }
            }
            return StreamResult(full.toString(), ttft, System.currentTimeMillis() - t0, false)
        } finally {
            conn.disconnect()
        }
    }

    private fun streamGemini(
        cfg: ProviderConfig,
        systemPrompt: String,
        history: List<ChatMessage>,
        cancelFlag: AtomicBoolean,
        onDelta: (String) -> Unit,
        onTtft: ((Long) -> Unit)?,
    ): StreamResult {
        if (cfg.apiKey.isBlank()) throw IllegalStateException("Please enter your Gemini API Key in Settings.")
        val contents = JSONArray()
        history.takeLast(24).forEach { m ->
            val role = if (m.role == "assistant") "model" else "user"
            contents.put(
                JSONObject()
                    .put("role", role)
                    .put("parts", JSONArray().put(JSONObject().put("text", m.content)))
            )
        }
        val payload = JSONObject().put("contents", contents)
        if (systemPrompt.isNotBlank()) {
            payload.put(
                "systemInstruction",
                JSONObject().put("parts", JSONArray().put(JSONObject().put("text", systemPrompt)))
            )
        }
        val model = cfg.activeModel.ifBlank { "gemini-2.5-flash" }.removePrefix("models/")
        val url = "${cfg.baseUrl.trimEnd('/')}/models/$model:streamGenerateContent?alt=sse&key=${cfg.apiKey}"

        val t0 = System.currentTimeMillis()
        var ttft = 0L
        val full = StringBuilder()

        val conn = openConn(url, "POST", "")
        try {
            OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { it.write(payload.toString()) }
            val code = conn.responseCode
            if (code !in 200..299) {
                val err = readBody(conn, code)
                throw IllegalStateException("Gemini HTTP $code: ${err.take(260)}")
            }
            BufferedReader(InputStreamReader(conn.inputStream, Charsets.UTF_8)).use { reader ->
                while (true) {
                    if (cancelFlag.get()) {
                        return StreamResult(full.toString(), ttft, System.currentTimeMillis() - t0, true)
                    }
                    val line = reader.readLine() ?: break
                    if (!line.startsWith("data:")) continue
                    val data = line.substring(5).trim()
                    if (data.isEmpty()) continue
                    val chunk = try { JSONObject(data) } catch (_: Exception) { continue }
                    val cands = chunk.optJSONArray("candidates") ?: continue
                    val parts = cands.optJSONObject(0)?.optJSONObject("content")?.optJSONArray("parts") ?: continue
                    for (i in 0 until parts.length()) {
                        val txt = parts.optJSONObject(i)?.optString("text", "") ?: ""
                        if (txt.isNotEmpty()) {
                            if (ttft == 0L) {
                                ttft = System.currentTimeMillis() - t0
                                onTtft?.invoke(ttft)
                            }
                            full.append(txt)
                            onDelta(txt)
                        }
                    }
                }
            }
            return StreamResult(full.toString(), ttft, System.currentTimeMillis() - t0, false)
        } finally {
            conn.disconnect()
        }
    }

    private fun openConn(url: String, method: String, apiKey: String): HttpURLConnection {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.requestMethod = method
        conn.connectTimeout = 20_000
        conn.readTimeout = 90_000
        conn.setRequestProperty("Accept", "text/event-stream, application/json")
        conn.setRequestProperty("User-Agent", "AvelinCode-Android")
        if (apiKey.isNotBlank()) {
            conn.setRequestProperty("Authorization", "Bearer $apiKey")
        }
        if (method == "POST") {
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        }
        return conn
    }

    private fun readBody(conn: HttpURLConnection, code: Int): String {
        val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
        return stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
    }
}
