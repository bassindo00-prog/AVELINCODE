package com.avelincode.app.updater

import org.json.JSONObject

data class AndroidAsset(
    val downloadUrl: String,
    val sha256: String,
    val filename: String,
    val sizeBytes: Long,
    val versionCode: Int,
)

data class UpdateManifest(
    val version: String,
    val releaseDate: String,
    val channel: String,
    val minSupportedVersion: String,
    val changelog: List<String>,
    val android: AndroidAsset?,
) {
    companion object {
        private val SHA256_REGEX = Regex("^[0-9a-fA-F]{64}$")

        fun parse(jsonText: String, allowLocalhostHttp: Boolean = false): UpdateManifest {
            val obj = JSONObject(jsonText)
            val version = obj.optString("version", "").trim().removePrefix("v")
            require(version.isNotEmpty()) { "Manifest is missing 'version'" }

            val changelog = mutableListOf<String>()
            val arr = obj.optJSONArray("changelog")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val item = arr.optString(i, "").trim()
                    if (item.isNotEmpty()) changelog.add(item)
                }
            }

            val androidObj = obj.optJSONObject("android")
            val asset = if (androidObj != null && androidObj.optString("download_url").isNotBlank()) {
                val url = androidObj.getString("download_url").trim()
                validateUrl(url, allowLocalhostHttp)
                val sha = androidObj.optString("sha256", "").trim().lowercase()
                require(SHA256_REGEX.matches(sha)) { "Invalid SHA-256 checksum in manifest" }
                AndroidAsset(
                    downloadUrl = url,
                    sha256 = sha,
                    filename = androidObj.optString("filename", "AvelinCode.apk").ifBlank { "AvelinCode.apk" },
                    sizeBytes = androidObj.optLong("size_bytes", 0L),
                    versionCode = androidObj.optInt("version_code", 0),
                )
            } else {
                null
            }

            return UpdateManifest(
                version = version,
                releaseDate = obj.optString("release_date", ""),
                channel = obj.optString("channel", if (version.contains("-")) "beta" else "stable"),
                minSupportedVersion = obj.optString("min_supported_version", "1.0.0"),
                changelog = changelog,
                android = asset,
            )
        }

        fun validateUrl(url: String, allowLocalhostHttp: Boolean = false) {
            val lower = url.lowercase()
            val ok = lower.startsWith("https://") || (
                allowLocalhostHttp && (lower.startsWith("http://127.0.0.1") || lower.startsWith("http://localhost"))
            )
            require(ok) { "Insecure update download URL rejected: $url" }
        }
    }
}

object SemVer {
    private val RE = Regex("^v?(\\d+)\\.(\\d+)\\.(\\d+)(?:-([0-9A-Za-z.-]+))?$")

    fun compare(a: String, b: String): Int {
        val pa = parse(a)
        val pb = parse(b)
        for (i in 0..3) {
            val d = pa.nums[i].compareTo(pb.nums[i])
            if (d != 0) return d
        }
        return pa.pre.compareTo(pb.pre)
    }

    fun isNewer(candidate: String, current: String): Boolean = compare(candidate, current) > 0

    private data class Parsed(val nums: IntArray, val pre: String)

    private fun parse(v: String): Parsed {
        val m = RE.matchEntire(v.trim()) ?: return Parsed(intArrayOf(0, 0, 0, 0), "")
        val major = m.groupValues[1].toInt()
        val minor = m.groupValues[2].toInt()
        val patch = m.groupValues[3].toInt()
        val pre = m.groupValues[4]
        val isStable = if (pre.isEmpty()) 1 else 0
        return Parsed(intArrayOf(major, minor, patch, isStable), pre)
    }
}
