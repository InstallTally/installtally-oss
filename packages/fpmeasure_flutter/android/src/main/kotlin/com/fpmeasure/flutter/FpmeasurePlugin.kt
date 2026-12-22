package com.fpmeasure.flutter

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.AtomicFile
import com.android.installreferrer.api.InstallReferrerClient
import com.android.installreferrer.api.InstallReferrerStateListener
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.UUID

/** Explicit calls only. No ad IDs, IP matching, background startup or auto-consent. */
class FpmeasurePlugin : FlutterPlugin, MethodChannel.MethodCallHandler {
    private lateinit var context: Context
    private var channel: MethodChannel? = null
    private val handler = Handler(Looper.getMainLooper())
    private var cancelPending: (() -> Unit)? = null

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        context = binding.applicationContext
        channel = MethodChannel(binding.binaryMessenger, "fpmeasure/install_referrer")
        channel!!.setMethodCallHandler(this)
    }

    private fun file(product: String): AtomicFile {
        val name = MessageDigest.getInstance("SHA-256").digest(product.toByteArray())
            .joinToString("") { "%02x".format(it) }
        // noBackupFilesDir prevents restoring an old installation identity after reinstall.
        return AtomicFile(File(context.noBackupFilesDir, "fpmeasure_$name.json"))
    }

    @Synchronized private fun state(product: String, mark: Boolean = false): JSONObject {
        val file = file(product)
        val state = try { JSONObject(String(file.readFully())) } catch (_: Exception) {
            JSONObject().put("installation_id", UUID.randomUUID().toString()).put("reported", false)
        }
        if (mark) state.put("reported", true)
        val stream = file.startWrite()
        try { stream.write(state.toString().toByteArray()); file.finishWrite(stream) }
        catch (e: Exception) { file.failWrite(stream); throw e }
        return state
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        if (call.method !in listOf("getReferrer", "markAttributed")) { result.notImplemented(); return }
        val product = call.argument<String>("product_id")
        if (product.isNullOrBlank() || product.length > 200) { result.error("invalid_product", "Product ID required", null); return }
        try {
            if (call.method == "markAttributed") { state(product, true); result.success(null); return }
            val state = state(product)
            if (state.optBoolean("reported")) { result.success(mapOf("reported" to true)); return }
            if (cancelPending != null) { result.error("busy", "Retry later", null); return }
            val client = InstallReferrerClient.newBuilder(context).build()
            var finished = false
            lateinit var timeout: Runnable
            fun finish(referrer: String?, error: String?) {
                if (finished) return
                finished = true
                handler.removeCallbacks(timeout)
                cancelPending = null
                try { client.endConnection() } catch (_: Exception) { }
                if (error != null) result.error("referrer_unavailable", error, null)
                else result.success(mapOf("installation_id" to state.getString("installation_id"), "referrer" to referrer, "reported" to false))
            }
            timeout = Runnable { finish(null, "Referrer timeout") }
            cancelPending = { finish(null, "Engine detached") }
            handler.postDelayed(timeout, 8000)
            try { client.startConnection(object : InstallReferrerStateListener {
                override fun onInstallReferrerSetupFinished(responseCode: Int) {
                    handler.post {
                        if (finished) return@post
                        if (responseCode != InstallReferrerClient.InstallReferrerResponse.OK) {
                            finish(null, "Referrer unavailable"); return@post
                        }
                        try { finish(client.installReferrer.installReferrer, null) }
                        catch (_: Exception) { finish(null, "Referrer read failed") }
                    }
                }
                override fun onInstallReferrerServiceDisconnected() {
                    handler.post { finish(null, "Referrer disconnected") }
                }
            }) } catch (_: Exception) { finish(null, "Referrer connection failed") }
        } catch (_: Exception) { result.error("local_state_unavailable", "Retry later", null) }
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        cancelPending?.invoke()
        channel?.setMethodCallHandler(null)
        channel = null
    }
}
