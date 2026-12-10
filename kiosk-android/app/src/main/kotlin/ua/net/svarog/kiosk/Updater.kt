package ua.net.svarog.kiosk

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.DigestInputStream
import java.security.MessageDigest
import java.util.concurrent.Executors
import ua.net.svarog.kiosk.core.ShellOffer
import ua.net.svarog.kiosk.core.UpdateBackoff
import ua.net.svarog.kiosk.core.Updates

/**
 * The shell updates itself from our site (P-144 D8). The plan names
 * `shell: {version_code, sha256, path}` when the server's APK is newer; the
 * shell downloads it from the one origin (no redirect followed), checks the
 * hash and that the archive is ours -- same package, the announced version,
 * signed by the key this shell is signed with -- and installs it through
 * `PackageInstaller` only while the screen is dark or the table is free.
 * Silent because the app is the Device Owner; Android itself refuses an APK
 * signed by any other key. A refused download or install waits before the next
 * try ([UpdateBackoff]: an hour, doubling), so a bad offer costs one attempt an
 * hour, not one a beat.
 */
object Updater {
    const val ACTION_INSTALLED = "ua.net.svarog.kiosk.INSTALLED"
    private const val TAG = "PrometheyaKiosk"
    private const val MAX_BYTES = 100L * 1024 * 1024

    private val worker = Executors.newSingleThreadExecutor()

    @Volatile private var downloading = false
    @Volatile private var installing = false
    private var ready: Pair<ShellOffer, File>? = null

    fun consider(context: Context, offer: ShellOffer) {
        if (!offer.isNewerThan(BuildConfig.VERSION_CODE.toLong())) return
        val current = ready
        if (current != null && current.first == offer && current.second.isFile) return
        if (downloading) return
        if (Kiosk.store.updateBackoff?.mayTry(offer, System.currentTimeMillis()) == false) return
        downloading = true
        val app = context.applicationContext
        worker.execute {
            try {
                val file = download(app, offer)
                Kiosk.main.post {
                    ready = offer to file
                    Kiosk.store.updateNote = "ready ${offer.versionCode}"
                    maybeInstall(app)
                }
            } catch (e: Exception) {
                Log.w(TAG, "update ${offer.versionCode} refused", e)
                Kiosk.main.post {
                    Kiosk.store.updateNote = "refused ${offer.versionCode}: ${e.message}"
                    holdBack(offer)
                }
            } finally {
                downloading = false
            }
        }
    }

    fun maybeInstall(context: Context) {
        val (offer, file) = ready ?: return
        if (installing || !file.isFile || !Policies.isOwner(context)) return
        if (Kiosk.store.updateBackoff?.mayTry(offer, System.currentTimeMillis()) == false) return
        val dark = !ScreenController.current().want
        if (!Updates.mayInstall(screenDark = dark, seated = Kiosk.seated)) return
        installing = true
        val app = context.applicationContext
        worker.execute {
            try {
                install(app, file)
            } catch (e: Exception) {
                Log.w(TAG, "install ${offer.versionCode} failed", e)
                Kiosk.main.post {
                    installing = false
                    Kiosk.store.updateNote = "install failed ${offer.versionCode}: ${e.message}"
                    holdBack(offer)
                }
            }
        }
    }

    fun onInstallResult(context: Context, status: Int, message: String?) {
        installing = false
        Kiosk.store.updateNote = "installer status $status ${message.orEmpty()}".trim()
        if (status == PackageInstaller.STATUS_SUCCESS) {
            ready = null
            Kiosk.store.updateBackoff = null
        } else {
            ready?.first?.let { holdBack(it) }
        }
    }

    /** The next try of this offer waits: an hour after the first refusal, doubling after each next one. */
    private fun holdBack(offer: ShellOffer) {
        val wait = UpdateBackoff.after(Kiosk.store.updateBackoff, offer, System.currentTimeMillis())
        Kiosk.store.updateBackoff = wait
        Log.w(TAG, "update ${offer.versionCode}: try ${wait.failures} refused, next in ${UpdateBackoff.waitMs(wait.failures) / 60_000} min")
    }

    val note: String? get() = Kiosk.store.updateNote

    private fun download(context: Context, offer: ShellOffer): File {
        val dir = File(context.noBackupFilesDir, "update").apply { mkdirs() }
        val part = File(dir, "shell.part")
        val apk = File(dir, "shell-${offer.versionCode}.apk")
        val url = Kiosk.origin.resolve(offer.path)
        // `owns` holds the scheme to the origin's: https, but for the debug emulator origin («Т-14e»).
        check(Kiosk.origin.owns(url)) { "not our origin" }
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.instanceFollowRedirects = false
        conn.connectTimeout = 15_000
        conn.readTimeout = 60_000
        try {
            check(conn.responseCode == 200) { "HTTP ${conn.responseCode}" }
            val digest = MessageDigest.getInstance("SHA-256")
            var total = 0L
            DigestInputStream(conn.inputStream, digest).use { input ->
                part.outputStream().use { out ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buffer)
                        if (n < 0) break
                        total += n
                        check(total <= MAX_BYTES) { "too large" }
                        out.write(buffer, 0, n)
                    }
                }
            }
            val sha = digest.digest().joinToString("") { "%02x".format(it) }
            check(sha == offer.sha256) { "sha256 mismatch" }
        } catch (e: Exception) {
            part.delete()
            throw e
        } finally {
            conn.disconnect()
        }
        verifyArchive(context, part, offer.versionCode)
        dir.listFiles()?.filter { it.name.endsWith(".apk") }?.forEach { it.delete() }
        check(part.renameTo(apk)) { "rename failed" }
        return apk
    }

    /** Same package, the announced version, the same signer as this shell. */
    @Suppress("DEPRECATION")
    private fun verifyArchive(context: Context, file: File, versionCode: Long) {
        val pm = context.packageManager
        val archive = pm.getPackageArchiveInfo(file.path, PackageManager.GET_SIGNING_CERTIFICATES)
        try {
            checkNotNull(archive) { "not an APK" }
            check(archive.packageName == context.packageName) { "another package" }
            check(archive.longVersionCode == versionCode) { "version ${archive.longVersionCode}, announced $versionCode" }
            val mine = pm.getPackageInfo(context.packageName, PackageManager.GET_SIGNING_CERTIFICATES).signingInfo
            val theirs = archive.signingInfo
            // Some Android versions read no signer from an archive; then Android's own check at install decides.
            if (mine != null && theirs != null) {
                val a = mine.apkContentsSigners.map { it.toCharsString() }.toSet()
                val b = theirs.apkContentsSigners.map { it.toCharsString() }.toSet()
                check(a == b) { "another signer" }
            }
        } catch (e: Exception) {
            file.delete()
            throw e
        }
    }

    private fun install(context: Context, file: File) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(context.packageName)
            if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            file.inputStream().use { input ->
                session.openWrite("shell.apk", 0, file.length()).use { out ->
                    input.copyTo(out)
                    session.fsync(out)
                }
            }
            // The installer fills the status extras in, so this intent must be mutable.
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val pi = PendingIntent.getBroadcast(
                context, 3,
                Intent(context, AlarmReceiver::class.java).setAction(ACTION_INSTALLED),
                flags,
            )
            session.commit(pi.intentSender)
        }
    }
}
