package com.avelincode.app

import android.app.AlertDialog
import android.content.Context
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.ProgressBar
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import com.avelincode.app.updater.UpdateCheckResult
import com.avelincode.app.updater.UpdateInstaller
import com.avelincode.app.updater.UpdateManager
import com.avelincode.app.updater.UpdateManifest
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : AppCompatActivity() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var updater: UpdateManager
    private var latestManifest: UpdateManifest? = null
    private var downloadedApk: File? = null

    private lateinit var tvCurrentVersion: TextView
    private lateinit var tvLatestVersion: TextView
    private lateinit var tvUpdateStatus: TextView
    private lateinit var tvReleaseDate: TextView
    private lateinit var tvLastChecked: TextView
    private lateinit var tvChangelog: TextView
    private lateinit var progressDownload: ProgressBar
    private lateinit var tvProgressDetail: TextView
    private lateinit var btnCheck: Button
    private lateinit var btnDownloadInstall: Button
    private lateinit var cbAutoCheck: CheckBox
    private lateinit var cbBgDownload: CheckBox
    private lateinit var cbBetaChannel: CheckBox

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        updater = UpdateManager(
            currentVersion = BuildConfig.VERSION_NAME,
            currentVersionCode = BuildConfig.VERSION_CODE,
            stableManifestUrl = BuildConfig.STABLE_MANIFEST_URL,
            releasesApiUrl = BuildConfig.RELEASES_API_URL,
        )

        tvCurrentVersion = findViewById(R.id.tvCurrentVersion)
        tvLatestVersion = findViewById(R.id.tvLatestVersion)
        tvUpdateStatus = findViewById(R.id.tvUpdateStatus)
        tvReleaseDate = findViewById(R.id.tvReleaseDate)
        tvLastChecked = findViewById(R.id.tvLastChecked)
        tvChangelog = findViewById(R.id.tvChangelog)
        progressDownload = findViewById(R.id.progressDownload)
        tvProgressDetail = findViewById(R.id.tvProgressDetail)
        btnCheck = findViewById(R.id.btnCheckUpdates)
        btnDownloadInstall = findViewById(R.id.btnDownloadInstall)
        cbAutoCheck = findViewById(R.id.cbAutoCheck)
        cbBgDownload = findViewById(R.id.cbBgDownload)
        cbBetaChannel = findViewById(R.id.cbBetaChannel)

        val prefs = getSharedPreferences("avelin_updates", Context.MODE_PRIVATE)
        tvCurrentVersion.text = "Current Version: v${BuildConfig.VERSION_NAME} (code ${BuildConfig.VERSION_CODE})"
        tvLastChecked.text = "Last Checked: ${prefs.getString("last_checked", "Never")}"
        cbAutoCheck.isChecked = prefs.getBoolean("auto_check", true)
        cbBgDownload.isChecked = prefs.getBoolean("bg_download", false)
        cbBetaChannel.isChecked = prefs.getBoolean("beta_channel", false)

        cbAutoCheck.setOnCheckedChangeListener { _, v -> prefs.edit().putBoolean("auto_check", v).apply() }
        cbBgDownload.setOnCheckedChangeListener { _, v -> prefs.edit().putBoolean("bg_download", v).apply() }
        cbBetaChannel.setOnCheckedChangeListener { _, v -> prefs.edit().putBoolean("beta_channel", v).apply() }

        btnCheck.setOnClickListener { runUpdateCheck() }
        btnDownloadInstall.setOnClickListener {
            val existing = downloadedApk
            if (existing != null && existing.exists()) {
                triggerApkInstall(existing)
            } else {
                startDownloadAndInstall()
            }
        }

        if (cbAutoCheck.isChecked) {
            runUpdateCheck()
        }
    }

    private fun runUpdateCheck() {
        btnCheck.isEnabled = false
        btnDownloadInstall.isEnabled = false
        tvUpdateStatus.text = "Status: Checking for updates…"
        val channel = if (cbBetaChannel.isChecked) "beta" else "stable"

        scope.launch {
            val res: UpdateCheckResult = withContext(Dispatchers.IO) {
                updater.checkForUpdates(channel)
            }
            val now = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US).format(Date())
            getSharedPreferences("avelin_updates", Context.MODE_PRIVATE)
                .edit().putString("last_checked", now).apply()

            btnCheck.isEnabled = true
            tvLastChecked.text = "Last Checked: $now"
            tvLatestVersion.text = "Latest Version: ${if (res.latestVersion.isNotBlank()) "v${res.latestVersion}" else "—"}"
            tvUpdateStatus.text = "Status: ${res.message}"

            val m = res.manifest
            latestManifest = m
            if (m != null) {
                tvReleaseDate.text = "Release Date: ${m.releaseDate.ifBlank { "—" }}"
                tvChangelog.text = if (m.changelog.isNotEmpty()) {
                    m.changelog.joinToString("\n") { "• $it" }
                } else {
                    "(No changelog provided)"
                }
            }

            if (res.status == "update_available" && m?.android != null) {
                btnDownloadInstall.isEnabled = true
                if (cbBgDownload.isChecked) {
                    startDownloadAndInstall(autoInstall = false)
                }
            }
        }
    }

    private fun startDownloadAndInstall(autoInstall: Boolean = true) {
        val asset = latestManifest?.android ?: return
        btnCheck.isEnabled = false
        btnDownloadInstall.isEnabled = false
        progressDownload.visibility = View.VISIBLE
        progressDownload.progress = 0
        tvProgressDetail.visibility = View.VISIBLE
        tvProgressDetail.text = "Downloading APK in background…"

        scope.launch {
            try {
                val apkFile = withContext(Dispatchers.IO) {
                    val dir = File(cacheDir, "updates")
                    updater.downloadAndVerifyApk(asset, dir) { p ->
                        runOnUiThread {
                            progressDownload.progress = p.percent
                            val mbDone = p.downloadedBytes / (1024.0 * 1024.0)
                            val mbTotal = p.totalBytes / (1024.0 * 1024.0)
                            tvProgressDetail.text = String.format(
                                Locale.US,
                                "Downloading… %.1f / %.1f MB (%d%%)",
                                mbDone,
                                mbTotal,
                                p.percent
                            )
                        }
                    }
                }
                downloadedApk = apkFile
                progressDownload.progress = 100
                tvProgressDetail.text = "SHA-256 verified OK • Ready to install"
                btnDownloadInstall.text = "Install APK Update"
                btnDownloadInstall.isEnabled = true
                btnCheck.isEnabled = true
                if (autoInstall) {
                    triggerApkInstall(apkFile)
                }
            } catch (e: Exception) {
                tvUpdateStatus.text = "Status: Download/Verification failed — ${e.message}"
                btnDownloadInstall.isEnabled = true
                btnCheck.isEnabled = true
            }
        }
    }

    private fun triggerApkInstall(apkFile: File) {
        if (!UpdateInstaller.canInstallPackages(this)) {
            AlertDialog.Builder(this)
                .setTitle("Allow App Installation")
                .setMessage(
                    "To install AVELIN CODE updates, please enable 'Allow from this source' " +
                        "in Android Settings, then return and tap Install APK Update."
                )
                .setPositiveButton("Open Settings") { _, _ ->
                    UpdateInstaller.openInstallPermissionSettings(this)
                }
                .setNegativeButton("Cancel", null)
                .show()
            return
        }
        UpdateInstaller.launchPackageInstaller(this, apkFile)
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
    }
}
