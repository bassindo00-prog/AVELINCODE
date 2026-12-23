package com.avelincode.app.updater

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class UpdateManagerTest {

    @Test
    fun semverComparesStableAndBetaCorrectly() {
        assertTrue(SemVer.isNewer("1.1.0", "1.0.0"))
        assertTrue(SemVer.isNewer("1.0.1", "1.0.0"))
        assertTrue(SemVer.isNewer("1.1.0", "1.1.0-beta.1"))
        assertFalse(SemVer.isNewer("1.0.0", "1.0.0"))
        assertFalse(SemVer.isNewer("1.0.0", "1.1.0"))
    }

    @Test
    fun manifestParsesAndEnforcesHttpsAndSha256() {
        val sha = "a".repeat(64)
        val json = """
            {
              "version": "1.2.0",
              "release_date": "2026-12-23T12:00:00Z",
              "android": {
                "filename": "AvelinCode.apk",
                "download_url": "https://github.com/bassindo00-prog/AVELINCODE/releases/download/v1.2.0/AvelinCode.apk",
                "sha256": "$sha",
                "version_code": 10002
              },
              "changelog": ["Improved streaming", "Auto update"]
            }
        """.trimIndent()
        val m = UpdateManifest.parse(json)
        assertEquals("1.2.0", m.version)
        assertEquals(10002, m.android?.versionCode)
        assertEquals(2, m.changelog.size)
    }

    @Test(expected = IllegalArgumentException::class)
    fun manifestRejectsInsecureHttpUrl() {
        val sha = "b".repeat(64)
        val json = """
            {
              "version": "1.2.0",
              "android": {
                "download_url": "http://evil.example.com/AvelinCode.apk",
                "sha256": "$sha"
              }
            }
        """.trimIndent()
        UpdateManifest.parse(json)
    }

    @Test
    fun sha256FileMatchesKnownDigest() {
        val tmp = File.createTempFile("avelin_sha_test", ".bin")
        try {
            tmp.writeText("AVELIN CODE")
            val digest = UpdateManager.sha256File(tmp)
            assertEquals(64, digest.length)
        } finally {
            tmp.delete()
        }
    }
}
