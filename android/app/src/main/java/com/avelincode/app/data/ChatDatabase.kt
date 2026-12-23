package com.avelincode.app.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper

data class ChatSession(
    val id: Long,
    val title: String,
    val updatedAt: Long,
)

data class ChatMessage(
    val id: Long,
    val sessionId: Long,
    val role: String, // user | assistant
    val content: String,
    val model: String = "",
    val ttftMs: Long = 0L,
    val createdAt: Long = System.currentTimeMillis(),
)

class ChatDatabase(context: Context) : SQLiteOpenHelper(context, "avelin_mobile.db", null, 1) {

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                model TEXT DEFAULT '',
                ttft_ms INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL,
                FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
            )
            """.trimIndent()
        )
        db.execSQL("CREATE INDEX idx_msg_session ON messages(session_id, id)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        // Preserves existing user chat history across app updates
    }

    fun createSession(title: String): Long {
        val now = System.currentTimeMillis()
        val cv = ContentValues().apply {
            put("title", title.ifBlank { "New Chat" }.take(64))
            put("updated_at", now)
        }
        return writableDatabase.insert("sessions", null, cv)
    }

    fun listSessions(limit: Int = 50): List<ChatSession> {
        val out = mutableListOf<ChatSession>()
        readableDatabase.rawQuery(
            "SELECT id, title, updated_at FROM sessions ORDER BY updated_at DESC LIMIT ?",
            arrayOf(limit.toString())
        ).use { c ->
            while (c.moveToNext()) {
                out.add(ChatSession(c.getLong(0), c.getString(1), c.getLong(2)))
            }
        }
        return out
    }

    fun deleteSession(sessionId: Long) {
        writableDatabase.delete("messages", "session_id = ?", arrayOf(sessionId.toString()))
        writableDatabase.delete("sessions", "id = ?", arrayOf(sessionId.toString()))
    }

    fun addMessage(sessionId: Long, role: String, content: String, model: String = "", ttftMs: Long = 0L): Long {
        val now = System.currentTimeMillis()
        val cv = ContentValues().apply {
            put("session_id", sessionId)
            put("role", role)
            put("content", content)
            put("model", model)
            put("ttft_ms", ttftMs)
            put("created_at", now)
        }
        val id = writableDatabase.insert("messages", null, cv)
        val upd = ContentValues().apply { put("updated_at", now) }
        writableDatabase.update("sessions", upd, "id = ?", arrayOf(sessionId.toString()))
        return id
    }

    fun getMessages(sessionId: Long): List<ChatMessage> {
        val out = mutableListOf<ChatMessage>()
        readableDatabase.rawQuery(
            "SELECT id, session_id, role, content, model, ttft_ms, created_at FROM messages WHERE session_id = ? ORDER BY id ASC",
            arrayOf(sessionId.toString())
        ).use { c ->
            while (c.moveToNext()) {
                out.add(
                    ChatMessage(
                        id = c.getLong(0),
                        sessionId = c.getLong(1),
                        role = c.getString(2),
                        content = c.getString(3),
                        model = c.getString(4) ?: "",
                        ttftMs = c.getLong(5),
                        createdAt = c.getLong(6),
                    )
                )
            }
        }
        return out
    }
}
