package com.avelincode.app.updater

import org.json.JSONArray
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

data class UpdateCheckResult(
    val status: String, // up_to_date | update_available | error
    val currentVersion: String,
    val latestVersion: String = "",
    val manifest: UpdateManifest? = null,
    val message: String = "",
)

data class DownloadProgress(
    val downloadedBytes: Long,
    val totalBytes: Long,
) {
    val percent: Int
        get() = if (totalBytes <= 0L) 0 else ((downloadedBytes * 100L) / totalBytes).toInt().coerceIn(0, 100)
}

class UpdateManager(
    private val currentVersion: String,
    private val currentVersionCode: Int,
    private val stableManifestUrl: String,
    private val releasesApiUrl: String,
    private val allowLocalhostHttp: Boolean = false,
) {
    fun checkForUpdates(channel: String = "stable"): UpdateCheckResult {
        return try {
            val manifest = if (channel.lowercase() == "beta") {
                fetchLatestBetaManifest()
            } else {
                fetchManifestFromUrl(stableManifestUrl)
            } ?: return UpdateCheckResult(
                status = "up_to_date",
                currentVersion = currentVersion,
                latestVersion = currentVersion,
                message = "You are on the latest version.",
            )

            val newerBySemVer = SemVer.isNewer(manifest.version, currentVersion)
            val newerByCode = (manifest.android?.versionCode ?: 0) > currentVersionCode
            if (newerBySemVer || newerByCode) {
                UpdateCheckResult(
                    status = "update_available",
                    currentVersion = currentVersion,
                    latestVersion = manifest.version,
                    manifest = manifest,
                    message = "AVELIN CODE v${manifest.version} is available.",
                )
            } else {
                UpdateCheckResult(
                    status = "up_to_date",
                    currentVersion = currentVersion,
                    latestVersion = manifest.version,
                    manifest = manifest,
                    message = "AVELIN CODE v$currentVersion is up to date.",
                )
            }
        } catch (e: HttpNotFoundException) {
            UpdateCheckResult(
                status = "up_to_date",
                currentVersion = currentVersion,
                latestVersion = currentVersion,
                message = "No newer release published yet.",
            )
        } catch (e: Exception) {
            UpdateCheckResult(
                status = "error",
                currentVersion = currentVersion,
                message = e.message ?: "Failed to check for updates",
            )
        }
    }

    fun downloadAndVerifyApk(
        asset: AndroidAsset,
        targetDir: File,
        onProgress: ((DownloadProgress) -> Unit)? = null,
    ): File {
        UpdateManifest.validateUrl(asset.downloadUrl, allowLocalhostHttp)
        targetDir.mkdirs()
        val finalFile = File(targetDir, asset.filename.ifBlank { "AvelinCode.apk" })
        val partFile = File(targetDir, "${finalFile.name}.part")

        if (finalFile.exists() && sha256File(finalFile).equals(asset.sha256, ignoreCase = true)) {
            onProgress?.invoke(DownloadProgress(finalFile.length(), finalFile.length()))
            return finalFile
        }
        finalFile.delete()

        val conn = openConnection(asset.downloadUrl)
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                throw IllegalStateException("Download failed with HTTP $code")
            }
            val total = conn.contentLengthLong.takeIf { it > 0 } ?: asset.sizeBytes
            val digest = MessageDigest.getInstance("SHA-256")
            var downloaded = 0L

            conn.inputStream.use { input ->
                FileOutputStream(partFile).use { out ->
                    val buf = ByteArray(65536)
                    while (true) {
                        val read = input.read(buf)
                        if (read <= 0) break
                        out.write(buf, 0, read)
                        digest.update(buf, 0, read)
                        downloaded += read
                        onProgress?.invoke(DownloadProgress(downloaded, total))
                    }
                }
            }

            val actualSha = digest.digest().joinToString("") { "%02x".format(it) }
            if (!actualSha.equals(asset.sha256, ignoreCase = true)) {
                partFile.delete()
                throw SecurityException(
                    "SHA-256 verification failed! Expected ${asset.sha256.take(12)}…, got ${actualSha.take(12)}…"
                )
            }
            if (!partFile.renameTo(finalFile)) {
                partFile.copyTo(finalFile, overwrite = true)
                partFile.delete()
            }
            return finalFile
        } catch (e: Exception) {
            partFile.delete()
            throw e
        } finally {
            conn.disconnect()
        }
    }

    private fun fetchManifestFromUrl(url: String): UpdateManifest {
        val body = httpGetText(url)
        return UpdateManifest.parse(body, allowLocalhostHttp)
    }

    private fun fetchLatestBetaManifest(): UpdateManifest? {
        val body = httpGetText("$releasesApiUrl?per_page=10")
        val arr = JSONArray(body)
        var best: UpdateManifest? = null
        for (i in 0 until arr.length()) {
            val rel = arr.optJSONObject(i) ?: continue
            if (rel.optBoolean("draft", false)) continue
            val assets = rel.optJSONArray("assets") ?: continue
            for (j in 0 until assets.length()) {
                val a = assets.optJSONObject(j) ?: continue
                if (a.optString("name") == "update-manifest.json") {
                    val mUrl = a.optString("browser_download_url", "")
                    if (mUrl.isNotBlank()) {
                        val candidate = fetchManifestFromUrl(mUrl)
                        if (best == null || SemVer.isNewer(candidate.version, best.version)) {
                            best = candidate
                        }
                    }
                }
            }
        }
        return best
    }

    private fun httpGetText(url: String): String {
        val conn = openConnection(url)
        try {
            val code = conn.responseCode
            if (code == 404) throw HttpNotFoundException("HTTP 404: $url")
            if (code !in 200..299) throw IllegalStateException("HTTP $code from $url")
            return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    private fun openConnection(url: String): HttpURLConnection {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.instanceFollowRedirects = true
        conn.connectTimeout = 15_000
        conn.readTimeout = 30_000
        conn.setRequestProperty("User-Agent", "AvelinCode-Android/$currentVersion")
        conn.setRequestProperty("Accept", "application/json")
        return conn
    }

    class HttpNotFoundException(msg: String) : RuntimeException(msg)

    companion object {
        fun sha256File(file: File): String {
            val md = MessageDigest.getInstance("SHA-256")
            file.inputStream().use { input ->
                val buf = ByteArray(65536)
                while (true) {
                    val n = input.read(buf)
                    if (n <= 0) break
                    md.update(buf, 0, n)
                }
            }
            return md.digest().joinToString("") { "%02x".format(it) }
        }
    }
}
