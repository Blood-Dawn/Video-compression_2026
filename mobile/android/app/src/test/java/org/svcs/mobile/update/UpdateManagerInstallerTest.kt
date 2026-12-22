package org.svcs.mobile.update

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateManagerInstallerTest {
    @Test
    fun fdroidClientsAreStoreManaged() {
        assertTrue(UpdateManager.isStoreManagedInstaller("org.fdroid.fdroid"))
        assertTrue(UpdateManager.isStoreManagedInstaller("org.fdroid.basic"))
        assertTrue(UpdateManager.isStoreManagedInstaller("com.looker.droidify"))
    }

    @Test
    fun sideloadAndPackageInstallerAreNot() {
        assertFalse(UpdateManager.isStoreManagedInstaller(null))
        assertFalse(UpdateManager.isStoreManagedInstaller("com.google.android.packageinstaller"))
    }
}
