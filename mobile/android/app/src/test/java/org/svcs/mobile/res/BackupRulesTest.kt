package org.svcs.mobile.res

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element

/** Staged footage and history must stay out of cloud backup and phone to phone transfer. */
class BackupRulesTest {
    private val mustExclude = listOf("datastore", "pending_uploads", "security_cam", "compression_history.json")

    private fun filePathsIn(root: Element): Set<String> {
        val nodes = root.getElementsByTagName("exclude")
        return (0 until nodes.length).map { nodes.item(it) as Element }
            .filter { it.getAttribute("domain") == "file" }.map { it.getAttribute("path") }.toSet()
    }

    private fun root(name: String): Element =
        DocumentBuilderFactory.newInstance().newDocumentBuilder()
            .parse(File("src/main/res/xml/$name")).documentElement

    @Test
    fun dataExtractionRulesExcludeStagedFilesInBothSections() {
        val root = root("data_extraction_rules.xml")
        for (section in listOf("cloud-backup", "device-transfer")) {
            val el = root.getElementsByTagName(section)
            assertEquals(1, el.length)
            assertTrue(section, filePathsIn(el.item(0) as Element).containsAll(mustExclude))
        }
    }

    @Test
    fun legacyBackupRulesExcludeStagedFiles() {
        assertTrue(filePathsIn(root("backup_rules.xml")).containsAll(mustExclude))
    }
}
