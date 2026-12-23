package com.avelincode.app.ai

import android.content.Context
import org.json.JSONArray

data class ProviderConfig(
    val id: String,
    val name: String,
    val protocol: String, // openai | gemini
    val baseUrl: String,
    val apiKey: String,
    val activeModel: String,
)

class ProviderStore(context: Context) {
    private val prefs = context.getSharedPreferences("avelin_ai_providers", Context.MODE_PRIVATE)

    companion object {
        const val ID_VPS = "vps-llm"
        const val ID_GEMINI = "gemini"
        const val ID_OPENAI = "openai"
        const val ID_CUSTOM = "custom"

        const val VPS_BASE_URL = "http://151.244.239.230:8643/llm/v1"
        const val VPS_API_KEY = "freellmapi-4027ef7e7d4ef5e84ed3398e920c06e76961d68f642ef844"
        const val GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
        const val OPENAI_BASE_URL = "https://api.openai.com/v1"

        const val DEFAULT_SYSTEM_PROMPT =
            "You are AVELIN CODE, a senior AI coding assistant on Android. " +
                "Give clear, accurate, concise technical answers and clean code blocks with language tags."
    }

    var activeProviderId: String
        get() = prefs.getString("active_provider", ID_VPS) ?: ID_VPS
        set(value) = prefs.edit().putString("active_provider", value).apply()

    var systemPrompt: String
        get() = prefs.getString("system_prompt", DEFAULT_SYSTEM_PROMPT) ?: DEFAULT_SYSTEM_PROMPT
        set(value) = prefs.edit().putString("system_prompt", value).apply()

    fun getApiKey(providerId: String): String {
        if (providerId == ID_VPS) {
            return prefs.getString("key_$providerId", "")?.ifBlank { VPS_API_KEY } ?: VPS_API_KEY
        }
        return prefs.getString("key_$providerId", "") ?: ""
    }

    fun setApiKey(providerId: String, key: String) {
        prefs.edit().putString("key_$providerId", key.trim()).apply()
    }

    fun getBaseUrl(providerId: String): String {
        val saved = prefs.getString("url_$providerId", "") ?: ""
        return when (providerId) {
            ID_VPS -> saved.ifBlank { VPS_BASE_URL }
            ID_GEMINI -> GEMINI_BASE_URL
            ID_OPENAI -> OPENAI_BASE_URL
            else -> saved.ifBlank { "https://openrouter.ai/api/v1" }
        }
    }

    fun setBaseUrl(providerId: String, url: String) {
        prefs.edit().putString("url_$providerId", url.trim().trimEnd('/')).apply()
    }

    fun getActiveModel(providerId: String): String {
        val saved = prefs.getString("model_$providerId", "") ?: ""
        return when (providerId) {
            ID_VPS -> saved.ifBlank { "auto" }
            ID_GEMINI -> saved.ifBlank { "gemini-2.5-flash" }
            ID_OPENAI -> saved.ifBlank { "gpt-4o-mini" }
            else -> saved.ifBlank { "auto" }
        }
    }

    fun setActiveModel(providerId: String, model: String) {
        prefs.edit().putString("model_$providerId", model.trim()).apply()
    }

    fun getCachedModels(providerId: String): List<String> {
        val raw = prefs.getString("models_cache_$providerId", "") ?: ""
        if (raw.isBlank()) {
            return when (providerId) {
                ID_VPS -> listOf("auto")
                ID_GEMINI -> listOf("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash")
                ID_OPENAI -> listOf("gpt-4o-mini", "gpt-4o", "o3-mini")
                else -> listOf(getActiveModel(providerId))
            }
        }
        return try {
            val arr = JSONArray(raw)
            List(arr.length()) { arr.getString(it) }
        } catch (_: Exception) {
            listOf(getActiveModel(providerId))
        }
    }

    fun setCachedModels(providerId: String, models: List<String>) {
        val arr = JSONArray()
        models.distinct().forEach { arr.put(it) }
        prefs.edit().putString("models_cache_$providerId", arr.toString()).apply()
    }

    fun activeConfig(): ProviderConfig {
        val pid = activeProviderId
        val (name, proto) = when (pid) {
            ID_VPS -> "AVELIN VPS LLM" to "openai"
            ID_GEMINI -> "Google Gemini" to "gemini"
            ID_OPENAI -> "OpenAI" to "openai"
            else -> "Custom OpenAI-Compatible" to "openai"
        }
        return ProviderConfig(
            id = pid,
            name = name,
            protocol = proto,
            baseUrl = getBaseUrl(pid),
            apiKey = getApiKey(pid),
            activeModel = getActiveModel(pid),
        )
    }
}
