package com.avelincode.app

import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import com.avelincode.app.ai.LlmClient
import com.avelincode.app.ai.ProviderStore
import com.avelincode.app.data.ChatDatabase
import com.avelincode.app.data.ChatMessage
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
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

class MainActivity : AppCompatActivity() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val mainHandler = Handler(Looper.getMainLooper())

    private lateinit var db: ChatDatabase
    private lateinit var store: ProviderStore
    private lateinit var llm: LlmClient
    private lateinit var updater: UpdateManager

    private var activeSessionId: Long = -1L
    private var attachedName: String = ""
    private var attachedContent: String = ""
    private var cancelFlag: AtomicBoolean? = null
    private var isStreaming = false
    private var userScrolledUp = false
    private var isAutoScrolling = false

    private var latestManifest: UpdateManifest? = null
    private var downloadedApk: File? = null

    // Pages & tabs
    private lateinit var pageChat: View
    private lateinit var pageSettings: View
    private lateinit var pageUpdates: View
    private lateinit var tabChat: Button
    private lateinit var tabSettings: Button
    private lateinit var tabUpdates: Button
    private lateinit var tvHeaderSub: TextView

    // Chat views
    private lateinit var chatScroll: ScrollView
    private lateinit var chatContainer: LinearLayout
    private lateinit var btnModelPicker: Button
    private lateinit var btnAttachFile: Button
    private lateinit var tvAttachedFile: TextView
    private lateinit var etPrompt: EditText
    private lateinit var btnSend: Button
    private lateinit var btnStop: Button

    // Settings views
    private lateinit var spProvider: Spinner
    private lateinit var etApiKey: EditText
    private lateinit var tvApiKeyLabel: TextView
    private lateinit var tvBaseUrlLabel: TextView
    private lateinit var etBaseUrl: EditText
    private lateinit var etSystemPrompt: EditText
    private lateinit var tvProviderStatus: TextView
    private val providerIds = listOf(
        ProviderStore.ID_VPS,
        ProviderStore.ID_GEMINI,
        ProviderStore.ID_OPENAI,
        ProviderStore.ID_CUSTOM,
    )
    private val providerLabels = listOf(
        "AVELIN VPS LLM (368+ Models — Built-in)",
        "Google Gemini (API Key Only)",
        "OpenAI (API Key Only)",
        "Custom OpenAI-Compatible",
    )

    // Updates views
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

    private val filePicker = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri != null) readAttachedFile(uri)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        db = ChatDatabase(this)
        store = ProviderStore(this)
        llm = LlmClient()
        updater = UpdateManager(
            currentVersion = BuildConfig.VERSION_NAME,
            currentVersionCode = BuildConfig.VERSION_CODE,
            stableManifestUrl = BuildConfig.STABLE_MANIFEST_URL,
            releasesApiUrl = BuildConfig.RELEASES_API_URL,
        )

        bindViews()
        setupTabs()
        setupChat()
        setupSettings()
        setupUpdates()

        // Load latest session or show empty welcome
        val sessions = db.listSessions(1)
        if (sessions.isNotEmpty()) {
            loadSession(sessions.first().id)
        } else {
            showEmptyWelcome()
        }

        // Background prefetch VPS models so all 368+ models are ready in Model Picker
        if (store.getCachedModels(ProviderStore.ID_VPS).size <= 1) {
            prefetchActiveModelsSilently()
        }
    }

    private fun bindViews() {
        pageChat = findViewById(R.id.pageChat)
        pageSettings = findViewById(R.id.pageSettings)
        pageUpdates = findViewById(R.id.pageUpdates)
        tabChat = findViewById(R.id.tabChat)
        tabSettings = findViewById(R.id.tabSettings)
        tabUpdates = findViewById(R.id.tabUpdates)
        tvHeaderSub = findViewById(R.id.tvHeaderSub)

        chatScroll = findViewById(R.id.chatScroll)
        chatContainer = findViewById(R.id.chatContainer)
        btnModelPicker = findViewById(R.id.btnModelPicker)
        btnAttachFile = findViewById(R.id.btnAttachFile)
        tvAttachedFile = findViewById(R.id.tvAttachedFile)
        etPrompt = findViewById(R.id.etPrompt)
        btnSend = findViewById(R.id.btnSend)
        btnStop = findViewById(R.id.btnStop)

        spProvider = findViewById(R.id.spProvider)
        etApiKey = findViewById(R.id.etApiKey)
        tvApiKeyLabel = findViewById(R.id.tvApiKeyLabel)
        tvBaseUrlLabel = findViewById(R.id.tvBaseUrlLabel)
        etBaseUrl = findViewById(R.id.etBaseUrl)
        etSystemPrompt = findViewById(R.id.etSystemPrompt)
        tvProviderStatus = findViewById(R.id.tvProviderStatus)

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
    }

    private fun setupTabs() {
        fun selectTab(index: Int) {
            pageChat.visibility = if (index == 0) View.VISIBLE else View.GONE
            pageSettings.visibility = if (index == 1) View.VISIBLE else View.GONE
            pageUpdates.visibility = if (index == 2) View.VISIBLE else View.GONE
            tabChat.setTextColor(if (index == 0) Color.parseColor("#38BDF8") else Color.parseColor("#94A3B8"))
            tabSettings.setTextColor(if (index == 1) Color.parseColor("#38BDF8") else Color.parseColor("#94A3B8"))
            tabUpdates.setTextColor(if (index == 2) Color.parseColor("#38BDF8") else Color.parseColor("#94A3B8"))
        }
        tabChat.setOnClickListener { selectTab(0) }
        tabSettings.setOnClickListener { selectTab(1) }
        tabUpdates.setOnClickListener { selectTab(2) }
        selectTab(0)
    }

    // =========================================================================
    // CHAT TAB (Real-Time SSE Streaming + 60fps Smooth Reveal + History)
    // =========================================================================
    private fun setupChat() {
        findViewById<Button>(R.id.btnNewChat).setOnClickListener { startNewChat() }
        findViewById<Button>(R.id.btnHistory).setOnClickListener { showHistoryDialog() }
        btnModelPicker.setOnClickListener { showModelPickerDialog() }
        btnAttachFile.setOnClickListener { filePicker.launch(arrayOf("*/*")) }
        tvAttachedFile.setOnClickListener { clearAttachment() }
        btnSend.setOnClickListener { sendPrompt() }
        btnStop.setOnClickListener { cancelFlag?.set(true) }

        // Smart auto-scroll: follow long streaming replies automatically, pause only if user scrolls up
        chatScroll.setOnScrollChangeListener { _, _, scrollY, _, oldScrollY ->
            if (isAutoScrolling) return@setOnScrollChangeListener
            val maxScroll = max(0, chatContainer.height - chatScroll.height + chatScroll.paddingBottom)
            val distFromBottom = maxScroll - scrollY
            if (scrollY < oldScrollY - 10 && distFromBottom > 120) {
                userScrolledUp = true
            } else if (distFromBottom < 80) {
                userScrolledUp = false
            }
        }
        chatContainer.addOnLayoutChangeListener { _, _, _, _, bottom, _, _, _, oldBottom ->
            if (bottom > oldBottom && !userScrolledUp) {
                scrollToBottom(force = false)
            }
        }

        refreshHeaderAndModelButton()
    }

    private fun refreshHeaderAndModelButton() {
        val cfg = store.activeConfig()
        val count = store.getCachedModels(cfg.id).size
        val badge = if (count > 1) "${cfg.activeModel} ($count)  ▾" else "${cfg.activeModel}  ▾"
        btnModelPicker.text = badge
        tvHeaderSub.text = "${cfg.name} • ${cfg.activeModel}"
    }

    private fun startNewChat() {
        if (isStreaming) cancelFlag?.set(true)
        activeSessionId = -1L
        clearAttachment()
        showEmptyWelcome()
    }

    private fun showEmptyWelcome() {
        chatContainer.removeAllViews()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(24, 120, 24, 60)
        }
        val title = TextView(this).apply {
            text = "AVELIN CODE Mobile"
            setTextColor(Color.parseColor("#F8FAFC"))
            textSize = 20f
            setTypeface(null, Typeface.BOLD)
            gravity = Gravity.CENTER
        }
        val sub = TextView(this).apply {
            text = "AI Coding Agent siap pakai dengan AVELIN VPS LLM (368+ model) & Gemini API.\nTanya kode, debug error, atau lampirkan file di bawah."
            setTextColor(Color.parseColor("#94A3B8"))
            textSize = 13f
            gravity = Gravity.CENTER
            setPadding(0, 12, 0, 0)
        }
        box.addView(title)
        box.addView(sub)
        chatContainer.addView(box)
    }

    private fun loadSession(sessionId: Long) {
        activeSessionId = sessionId
        chatContainer.removeAllViews()
        val msgs = db.getMessages(sessionId)
        if (msgs.isEmpty()) {
            showEmptyWelcome()
            return
        }
        msgs.forEach { m -> addMessageBubble(m.role, m.content, m.model, m.ttftMs) }
        scrollToBottom()
    }

    private fun showHistoryDialog() {
        val sessions = db.listSessions(40)
        if (sessions.isEmpty()) {
            Toast.makeText(this, "Belum ada riwayat chat.", Toast.LENGTH_SHORT).show()
            return
        }
        val fmt = SimpleDateFormat("dd MMM HH:mm", Locale.getDefault())
        val items = sessions.map { "${it.title}\n${fmt.format(Date(it.updatedAt))}" }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("Chat History (${sessions.size})")
            .setItems(items) { _, idx -> loadSession(sessions[idx].id) }
            .setNeutralButton("New Chat") { _, _ -> startNewChat() }
            .setNegativeButton("Close", null)
            .show()
    }

    private fun showModelPickerDialog() {
        val cfg = store.activeConfig()
        val allModels = store.getCachedModels(cfg.id)
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(28, 16, 28, 8)
        }
        val search = EditText(this).apply {
            hint = "Cari dari ${allModels.size} model…"
        }
        val listView = ListView(this)
        val shown = allModels.toMutableList()
        val adapter = ArrayAdapter(this, android.R.layout.simple_list_item_1, shown)
        listView.adapter = adapter

        search.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                val q = s?.toString()?.trim()?.lowercase() ?: ""
                shown.clear()
                shown.addAll(if (q.isEmpty()) allModels else allModels.filter { it.lowercase().contains(q) })
                adapter.notifyDataSetChanged()
            }
            override fun afterTextChanged(s: Editable?) {}
        })

        container.addView(search)
        container.addView(listView, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 780))

        val dlg = AlertDialog.Builder(this)
            .setTitle("Pilih Model (${cfg.name})")
            .setView(container)
            .setNeutralButton("Refresh Models") { _, _ -> prefetchActiveModelsSilently(showToast = true) }
            .setNegativeButton("Close", null)
            .create()

        listView.setOnItemClickListener { _, _, pos, _ ->
            val picked = shown[pos]
            store.setActiveModel(cfg.id, picked)
            refreshHeaderAndModelButton()
            dlg.dismiss()
        }
        dlg.show()
    }

    private fun readAttachedFile(uri: Uri) {
        try {
            var name = "file.txt"
            contentResolver.query(uri, null, null, null, null)?.use { c ->
                val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (c.moveToFirst() && idx >= 0) name = c.getString(idx)
            }
            val text = contentResolver.openInputStream(uri)?.bufferedReader(Charsets.UTF_8)?.use {
                val buf = CharArray(32768)
                val n = it.read(buf)
                if (n > 0) String(buf, 0, n) else ""
            } ?: ""
            attachedName = name
            attachedContent = text
            tvAttachedFile.text = "📎 $name (${text.length} chars) — tap untuk hapus"
            tvAttachedFile.visibility = View.VISIBLE
        } catch (e: Exception) {
            Toast.makeText(this, "Gagal membaca file: ${e.message}", Toast.LENGTH_SHORT).show()
        }
    }

    private fun clearAttachment() {
        attachedName = ""
        attachedContent = ""
        tvAttachedFile.visibility = View.GONE
    }

    private fun sendPrompt() {
        if (isStreaming) return
        val raw = etPrompt.text.toString().trim()
        if (raw.isEmpty() && attachedContent.isEmpty()) return

        val displayMsg = if (attachedName.isNotEmpty()) "$raw\n\n[Attached: $attachedName]" else raw
        val fullMsg = if (attachedContent.isNotEmpty()) {
            "$raw\n\n--- Attached file: $attachedName ---\n$attachedContent"
        } else {
            raw
        }

        etPrompt.setText("")
        clearAttachment()

        if (activeSessionId < 0L) {
            chatContainer.removeAllViews()
            activeSessionId = db.createSession(raw.ifBlank { attachedName }.take(50))
        }

        db.addMessage(activeSessionId, "user", fullMsg)
        addMessageBubble("user", displayMsg, "", 0L)
        scrollToBottom(force = true)

        val cfg = store.activeConfig()
        val history = db.getMessages(activeSessionId)
        val (tvBody, tvMeta) = addStreamingAssistantBubble(cfg.activeModel)
        scrollToBottom(force = true)

        setBusy(true)
        val cancel = AtomicBoolean(false)
        cancelFlag = cancel

        // 60fps Adaptive Smooth Token Queue (eliminates bursty "BLAGGGG" dumps)
        val queueLock = Any()
        val pendingQueue = StringBuilder()
        val shownText = StringBuilder()
        var streamDone = false
        var drainScheduled = false

        val drainRunnable = object : Runnable {
            override fun run() {
                var chunk = ""
                var hasMore = false
                synchronized(queueLock) {
                    val qLen = pendingQueue.length
                    if (qLen > 0) {
                        val take = if (streamDone) {
                            max(4, min(28, ceil(qLen / 7.0).toInt()))
                        } else if (qLen <= 16) {
                            max(2, ceil(qLen / 4.0).toInt())
                        } else {
                            max(3, min(24, ceil(qLen / 10.0).toInt()))
                        }.coerceAtMost(qLen)
                        chunk = pendingQueue.substring(0, take)
                        pendingQueue.delete(0, take)
                    }
                    hasMore = pendingQueue.isNotEmpty()
                    if (!hasMore) drainScheduled = false
                }
                if (chunk.isNotEmpty()) {
                    shownText.append(chunk)
                    tvBody.text = shownText.toString()
                    scrollToBottom()
                }
                if (hasMore) {
                    mainHandler.postDelayed(this, 16L)
                }
            }
        }

        fun enqueueDelta(delta: String) {
            synchronized(queueLock) {
                pendingQueue.append(delta)
                if (!drainScheduled) {
                    drainScheduled = true
                    mainHandler.post(drainRunnable)
                }
            }
        }

        scope.launch {
            try {
                val res = withContext(Dispatchers.IO) {
                    llm.streamChat(
                        cfg = cfg,
                        systemPrompt = store.systemPrompt,
                        history = history,
                        cancelFlag = cancel,
                        onDelta = { d -> enqueueDelta(d) },
                        onTtft = { ms ->
                            mainHandler.post {
                                tvMeta.text = "${cfg.activeModel} • TTFT ${String.format(Locale.US, "%.2fs", ms / 1000.0)}"
                            }
                        },
                    )
                }
                synchronized(queueLock) {
                    streamDone = true
                    if (!drainScheduled && pendingQueue.isNotEmpty()) {
                        drainScheduled = true
                        mainHandler.post(drainRunnable)
                    }
                }
                val finalText = if (res.cancelled && res.text.isNotBlank()) "${res.text}\n\n_(Stopped)_" else res.text
                if (finalText.isNotBlank()) {
                    db.addMessage(activeSessionId, "assistant", finalText, cfg.activeModel, res.ttftMs)
                } else if (res.cancelled) {
                    tvBody.text = "_(Stopped)_"
                }
                val ttftStr = if (res.ttftMs > 0) "TTFT ${String.format(Locale.US, "%.2fs", res.ttftMs / 1000.0)} • " else ""
                val totStr = String.format(Locale.US, "%.1fs", res.totalMs / 1000.0)
                tvMeta.text = "${cfg.activeModel} • $ttftStr$totStr${if (res.cancelled) " • stopped" else ""}"
            } catch (e: Exception) {
                tvBody.text = "Error: ${e.message}"
                tvBody.setTextColor(Color.parseColor("#F87171"))
                tvMeta.text = "${cfg.activeModel} • error"
            } finally {
                setBusy(false)
            }
        }
    }

    private fun setBusy(busy: Boolean) {
        isStreaming = busy
        btnSend.visibility = if (busy) View.GONE else View.VISIBLE
        btnStop.visibility = if (busy) View.VISIBLE else View.GONE
    }

    private fun addMessageBubble(role: String, content: String, model: String, ttftMs: Long) {
        val isUser = role == "user"
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(if (isUser) R.drawable.bg_user_bubble else R.drawable.bg_assistant_bubble)
            setPadding(28, 22, 28, 22)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                setMargins(if (isUser) 48 else 0, 0, if (isUser) 0 else 24, 18)
            }
        }
        val head = TextView(this).apply {
            text = if (isUser) "You" else {
                val m = model.ifBlank { "AVELIN Agent" }
                if (ttftMs > 0) "$m • TTFT ${String.format(Locale.US, "%.2fs", ttftMs / 1000.0)}" else m
            }
            setTextColor(Color.parseColor(if (isUser) "#93C5FD" else "#38BDF8"))
            textSize = 11f
            setTypeface(null, Typeface.BOLD)
        }
        val body = TextView(this).apply {
            text = content
            setTextColor(Color.parseColor("#F1F5F9"))
            textSize = 14f
            setTextIsSelectable(true)
            setPadding(0, 8, 0, 0)
        }
        card.addView(head)
        card.addView(body)
        if (!isUser) {
            card.setOnLongClickListener {
                copyToClipboard(body.text.toString())
                true
            }
        }
        chatContainer.addView(card)
    }

    private fun addStreamingAssistantBubble(model: String): Pair<TextView, TextView> {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.bg_assistant_bubble)
            setPadding(28, 22, 28, 22)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, 0, 24, 18) }
        }
        val meta = TextView(this).apply {
            text = "$model • Connecting…"
            setTextColor(Color.parseColor("#38BDF8"))
            textSize = 11f
            setTypeface(null, Typeface.BOLD)
        }
        val body = TextView(this).apply {
            text = "Thinking…"
            setTextColor(Color.parseColor("#F1F5F9"))
            textSize = 14f
            setTextIsSelectable(true)
            setPadding(0, 8, 0, 0)
        }
        val copyBtn = TextView(this).apply {
            text = "📋 Copy"
            setTextColor(Color.parseColor("#94A3B8"))
            textSize = 11f
            setPadding(0, 12, 0, 0)
            setOnClickListener { copyToClipboard(body.text.toString()) }
        }
        card.addView(meta)
        card.addView(body)
        card.addView(copyBtn)
        chatContainer.addView(card)
        return body to meta
    }

    private fun copyToClipboard(text: String) {
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("AVELIN CODE", text))
        Toast.makeText(this, "Disalin ke clipboard", Toast.LENGTH_SHORT).show()
    }

    private fun scrollToBottom(force: Boolean = false) {
        if (force) userScrolledUp = false
        if (userScrolledUp) return
        chatScroll.post {
            if (userScrolledUp) return@post
            isAutoScrolling = true
            val targetY = max(0, chatContainer.height - chatScroll.height + chatScroll.paddingBottom + chatScroll.paddingTop)
            chatScroll.scrollTo(0, targetY)
            chatScroll.post { isAutoScrolling = false }
        }
    }

    // =========================================================================
    // SETTINGS / AI PROVIDERS TAB (API Key Only + Auto Discovery)
    // =========================================================================
    private fun setupSettings() {
        val adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, providerLabels)
        spProvider.adapter = adapter
        val curIdx = providerIds.indexOf(store.activeProviderId).coerceAtLeast(0)
        spProvider.setSelection(curIdx)
        etSystemPrompt.setText(store.systemPrompt)

        fun populateProviderFields(pid: String) {
            val isVps = pid == ProviderStore.ID_VPS
            val isCustom = pid == ProviderStore.ID_CUSTOM
            tvApiKeyLabel.visibility = if (isVps) View.GONE else View.VISIBLE
            etApiKey.visibility = if (isVps) View.GONE else View.VISIBLE
            tvBaseUrlLabel.visibility = if (isCustom) View.VISIBLE else View.GONE
            etBaseUrl.visibility = if (isCustom) View.VISIBLE else View.GONE
            etApiKey.setText(if (isVps) "" else store.getApiKey(pid))
            etBaseUrl.setText(store.getBaseUrl(pid))
            val cnt = store.getCachedModels(pid).size
            tvProviderStatus.text = if (isVps) {
                "Status: Built-in VPS Ready ($cnt models)"
            } else if (store.getApiKey(pid).isNotBlank()) {
                "Status: API Key saved ($cnt models cached)"
            } else {
                "Status: Masukkan API Key lalu tap Fetch Models"
            }
        }

        spProvider.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, pos: Int, id: Long) {
                populateProviderFields(providerIds[pos])
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        populateProviderFields(store.activeProviderId)

        findViewById<Button>(R.id.btnSaveProvider).setOnClickListener {
            val pid = providerIds[spProvider.selectedItemPosition]
            store.activeProviderId = pid
            if (pid != ProviderStore.ID_VPS) {
                store.setApiKey(pid, etApiKey.text.toString())
            }
            if (pid == ProviderStore.ID_CUSTOM) {
                store.setBaseUrl(pid, etBaseUrl.text.toString())
            }
            store.systemPrompt = etSystemPrompt.text.toString().trim()
            refreshHeaderAndModelButton()
            tvProviderStatus.text = "Status: Saved! Active provider = ${store.activeConfig().name}"
            Toast.makeText(this, "Provider disimpan", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.btnFetchModels).setOnClickListener {
            val pid = providerIds[spProvider.selectedItemPosition]
            store.activeProviderId = pid
            if (pid != ProviderStore.ID_VPS) store.setApiKey(pid, etApiKey.text.toString())
            if (pid == ProviderStore.ID_CUSTOM) store.setBaseUrl(pid, etBaseUrl.text.toString())
            tvProviderStatus.text = "Status: Fetching models…"
            prefetchActiveModelsSilently(showToast = true)
        }
    }

    private fun prefetchActiveModelsSilently(showToast: Boolean = false) {
        val cfg = store.activeConfig()
        scope.launch {
            try {
                val models = withContext(Dispatchers.IO) { llm.listModels(cfg) }
                if (models.isNotEmpty()) {
                    store.setCachedModels(cfg.id, models)
                    refreshHeaderAndModelButton()
                    tvProviderStatus.text = "Status: Connected — ${models.size} models discovered!"
                    if (showToast) Toast.makeText(this@MainActivity, "${models.size} model dimuat!", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                tvProviderStatus.text = "Status: Error — ${e.message}"
                if (showToast) Toast.makeText(this@MainActivity, "Gagal: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    // =========================================================================
    // UPDATES TAB (GitHub Releases APK Auto Updater — Zero GitHub Login)
    // =========================================================================
    private fun setupUpdates() {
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
                tabUpdates.text = "⬇ Updates •"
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
                                mbDone, mbTotal, p.percent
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
                if (autoInstall) triggerApkInstall(apkFile)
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
                    "Untuk memasang update AVELIN CODE, aktifkan 'Allow from this source' " +
                        "di Pengaturan Android, lalu kembali dan tap Install APK Update."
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
        cancelFlag?.set(true)
        scope.cancel()
    }
}
