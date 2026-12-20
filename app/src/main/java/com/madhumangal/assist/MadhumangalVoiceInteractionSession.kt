package com.madhumangal.assist

import android.Manifest
import android.app.assist.AssistContent
import android.app.assist.AssistStructure
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.service.voice.VoiceInteractionSession
import android.view.View
import androidx.core.content.ContextCompat
import com.madhumangal.MadhumangalApplication
import com.madhumangal.MainActivity
import com.madhumangal.R
import com.madhumangal.audio.AudioRecordingService
import com.madhumangal.core.audio.AudioRecordingState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel

/**
 * Lean `madhu-contract` voice interaction entry point (`io.github.fossrevive.madhumangal`).
 * Multi-assistant slot switching and manager UI live exclusively in `madhu-assistant`
 * (`io.github.fossrevive.assistant`), which drives Madhumangal via contract intents.
 */
class MadhumangalVoiceInteractionSession(
    context: Context
) : VoiceInteractionSession(context) {

    private val handler = Handler(Looper.getMainLooper())
    private val sessionScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var uiObserverJob: Job? = null

    private var pendingAssistBlocks: List<DetectedTextBlock> = emptyList()
    private var pendingFlatText: String = ""
    private var pendingScreenshot: Bitmap? = null
    private var latestFusedResult: DualScreenScanResult? = null
    private var assistReceived = false
    private var screenshotReceived = false
    private var dispatched = false
    private var suppressBubbleOnHide = false
    private var overlay: VoiceInteractionSessionOverlay? = null
    private var activeBotName: String = "Assistant"

    private val dispatchTimeoutRunnable = Runnable { dispatchFusedAssistResult() }

    override fun onCreateContentView(): View {
        val app = context.applicationContext as? MadhumangalApplication
        val created = VoiceInteractionSessionOverlay.build(
            context = context,
            initialTitle = "${resolveFallbackName()} Assistant",
            onClose = { dismissSessionCleanly() },
            onToggleMuteMic = {
                val nextMuted = !AudioRecordingState.isMicMuted.value
                app?.voiceAssistantManager?.setMicMuted(nextMuted)
            },
            onStopListening = { toggleListeningFromOverlay(app) },
            onInterruptAi = { app?.voiceAssistantManager?.interruptAi() },
            onScreenCapture = {
                triggerScreenAction(ScreenScanAction.READ_AND_OVERLAY, prioritizeQr = false, captureMode = ScreenScanCaptureMode.AUTO)
            },
            onScreenRecord = {
                triggerScreenAction(ScreenScanAction.SCAN_AND_OVERLAY, prioritizeQr = true, captureMode = ScreenScanCaptureMode.MEDIA_PROJECTION_PIXEL)
            },
            onStartBubble = { launchOrRequestFloatingBubble() },
            onExternalAssist = { triggerExternalAssistant() },
            onOpenApp = { launchAssistActivity() },
            onOpenAccessibilitySettings = { openAccessibilitySettingsFromSession() }
        )
        overlay = created
        return created.root
    }

    override fun onBackPressed() {
        dismissSessionCleanly()
    }

    private fun toggleListeningFromOverlay(app: MadhumangalApplication?) {
        if (AudioRecordingState.isRunning.value) {
            app?.voiceAssistantManager?.stopBotListening(stopService = true)
            overlay?.updateStatus(hasMicPermission(), false, false, false, false, false)
            overlay?.waveformView?.updateAudioState(0f, isActive = false, isMuted = false)
        } else if (hasMicPermission()) {
            AudioRecordingService.start(context.applicationContext)
            app?.voiceAssistantManager?.activateAssistantMode(speakPrompt = false)
            val vm = app?.voiceAssistantManager
            overlay?.updateStatus(true, true, false, vm?.isBotSpeaking?.value == true, vm?.isAiThinking?.value == true, AudioRecordingState.isSpeechDetected.value)
        } else {
            launchAssistActivity()
        }
    }

    private fun dismissSessionCleanly() {
        val app = context.applicationContext as? MadhumangalApplication
        ScreenScanOverlayService.dismissOverlay(context.applicationContext)
        app?.voiceAssistantManager?.stopSpeech()
        transitionToFloatingBubbleIfListening(app)
        finish()
    }

    private fun transitionToFloatingBubbleIfListening(app: MadhumangalApplication?) {
        if (suppressBubbleOnHide || !ExternalAssistantTriggerCoordinator.shared.canShowAssistantOverlay()) {
            return
        }
        val isListening = AudioRecordingState.isRunning.value ||
            app?.voiceAssistantManager?.isBotListeningSessionActive?.value == true
        if (isListening && Settings.canDrawOverlays(context) && !FloatingBubbleState.isActive.value) {
            FloatingAssistBubbleService.start(context.applicationContext)
        }
    }

    override fun onPrepareShow(args: Bundle?, showFlags: Int) {
        super.onPrepareShow(args, showFlags)
        setUiEnabled(shouldShowOverlay(args, showFlags))
    }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        activeInstance = this
        ExternalAssistantTriggerCoordinator.bindApplicationContext(context.applicationContext)
        resetSessionState()

        val showOverlay = shouldShowOverlay(args, showFlags)
        setUiEnabled(showOverlay)
        if (!showOverlay) {
            overlay?.hideOverlay()
            return
        }
        ExternalAssistantTriggerCoordinator.shared.onUserReinvokedAssistant()
        ensureOverlayAttachedAndVisible()

        val app = context.applicationContext as? MadhumangalApplication
        val micGranted = hasMicPermission()
        if (micGranted) {
            if (!AudioRecordingState.isRunning.value) {
                AudioRecordingService.start(context.applicationContext)
            }
            app?.voiceAssistantManager?.activateAssistantMode(speakPrompt = false)
        } else {
            overlay?.waveformView?.updateAudioState(0f, isActive = false, isMuted = false)
        }

        val capturing = micGranted && AudioRecordingState.isRunning.value
        val muted = AudioRecordingState.isMicMuted.value
        val voiceManager = app?.voiceAssistantManager
        val botName = voiceManager?.currentPreferences?.customBotName?.trim()
            ?.ifBlank { resolveFallbackName() } ?: activeBotName
        activeBotName = botName
        overlay?.titleView?.text = "$botName Assistant"
        overlay?.updateStatus(
            hasMicPermission = micGranted, isRunning = capturing, isMicMuted = muted,
            isBotSpeaking = voiceManager?.isBotSpeaking?.value == true,
            isAiThinking = voiceManager?.isAiThinking?.value == true,
            isSpeechDetected = AudioRecordingState.isSpeechDetected.value
        )
        overlay?.renderConversationHistory(voiceManager?.conversationEntries?.value.orEmpty(), botName)
        overlay?.updateAccessibilityPrompt(MadhuAccessibilityService.isEnabled(context))
        overlay?.previewView?.text = "Ready for voice command or screen scan"
        startUiObservers(app)
    }

    private fun ensureOverlayAttachedAndVisible() {
        if (overlay == null) {
            val created = onCreateContentView()
            runCatching { setContentView(created) }
        }
        overlay?.showOverlay()
        runCatching {
            if (window?.isShowing == false) {
                window?.show()
            }
        }
    }

    internal fun currentOverlayForTest(): VoiceInteractionSessionOverlay? = overlay

    internal fun hideSelfForExternalApp() {
        handler.post {
            suppressBubbleOnHide = true
            overlay?.hideOverlay()
            setUiEnabled(false)
            runCatching { window?.hide() }
            finish()
        }
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    override fun onHandleAssist(data: Bundle?, structure: AssistStructure?, content: AssistContent?) {
        super.onHandleAssist(data, structure, content)
        val metrics = context.resources.displayMetrics
        pendingAssistBlocks = structure?.let {
            AssistStructureTextExtractor.extractBlocks(it, metrics.widthPixels, metrics.heightPixels)
        }.orEmpty()
        pendingFlatText = structure?.let { extractAssistText(it) }.orEmpty()
        assistReceived = true
        scheduleOrDispatch()
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        super.onHandleScreenshot(screenshot)
        pendingScreenshot?.recycle()
        pendingScreenshot = screenshot?.copy(Bitmap.Config.ARGB_8888, false)
        screenshotReceived = true
        scheduleOrDispatch()
    }

    override fun onHide() {
        if (activeInstance === this) activeInstance = null
        handler.removeCallbacks(dispatchTimeoutRunnable)
        uiObserverJob?.cancel()
        uiObserverJob = null
        pendingScreenshot?.recycle()
        pendingScreenshot = null
        transitionToFloatingBubbleIfListening(context.applicationContext as? MadhumangalApplication)
        super.onHide()
    }

    override fun onDestroy() {
        if (activeInstance === this) activeInstance = null
        handler.removeCallbacks(dispatchTimeoutRunnable)
        uiObserverJob?.cancel(); sessionScope.cancel()
        pendingScreenshot?.recycle(); pendingScreenshot = null; overlay = null
        super.onDestroy()
    }

    private fun resetSessionState() {
        handler.removeCallbacks(dispatchTimeoutRunnable)
        dispatched = false; assistReceived = false; screenshotReceived = false; suppressBubbleOnHide = false
        pendingAssistBlocks = emptyList(); pendingFlatText = ""; latestFusedResult = null
        pendingScreenshot?.recycle(); pendingScreenshot = null
    }

    private fun startUiObservers(app: MadhumangalApplication?) {
        uiObserverJob?.cancel()
        uiObserverJob = VoiceInteractionSessionObserverHelper.start(
            scope = sessionScope,
            app = app,
            hasMicPermission = ::hasMicPermission,
            resolveFallbackName = ::resolveFallbackName,
            getBotName = { activeBotName },
            setBotName = { activeBotName = it },
            getOverlay = { overlay }
        )
    }

    private fun scheduleOrDispatch() {
        if (dispatched) return
        if (assistReceived && screenshotReceived) {
            handler.removeCallbacks(dispatchTimeoutRunnable)
            dispatchFusedAssistResult()
        } else {
            handler.removeCallbacks(dispatchTimeoutRunnable)
            handler.postDelayed(dispatchTimeoutRunnable, ASSIST_MERGE_WINDOW_MS)
        }
    }

    private fun dispatchFusedAssistResult() {
        if (dispatched) return
        dispatched = true
        handler.removeCallbacks(dispatchTimeoutRunnable)

        val metrics = context.resources.displayMetrics
        val validBitmap = pendingScreenshot?.takeIf { ScreenBitmapValidator.isBitmapNonBlank(it) }
        val blocks = pendingAssistBlocks
        if (validBitmap == null && blocks.isEmpty()) return

        val result = ScreenQrOcrProcessor.process(validBitmap, blocks, metrics.widthPixels, metrics.heightPixels, "assist_session")
        latestFusedResult = result
        if (!result.isEmpty) ScreenCaptureConsentStore.latestScanResult = result
        overlay?.previewView?.text = buildPreviewSummary(result)
    }

    private fun triggerScreenAction(
        action: ScreenScanAction,
        prioritizeQr: Boolean,
        captureMode: ScreenScanCaptureMode = ScreenScanCaptureMode.AUTO
    ) {
        suppressBubbleOnHide = true
        val voiceManager = (context.applicationContext as? MadhumangalApplication)?.voiceAssistantManager
        val speakSummary = voiceManager?.currentPreferences?.autoSpeakOnScreenCapture == true
        val scanIntent = ScreenScanIntent(action, speakSummary, prioritizeQr, "assist_session", captureMode)
        ScreenCaptureConsentStore.setPendingAssistContext(pendingScreenshot, pendingAssistBlocks)

        val cached = latestFusedResult
        if (captureMode != ScreenScanCaptureMode.MEDIA_PROJECTION_PIXEL && cached != null && !cached.isEmpty && voiceManager != null) {
            ScreenScanCoordinator.presentScanResult(
                context.applicationContext,
                cached,
                scanIntent,
                voiceManager,
                isHindi = false,
                accessibilityEnabled = MadhuAccessibilityService.isEnabled(context)
            )
        } else {
            ScreenScanCoordinator.triggerHandsFreeScan(context.applicationContext, scanIntent, voiceManager)
        }
        finish()
    }

    private fun triggerExternalAssistant() {
        ExternalAssistantTriggerCoordinator.bindApplicationContext(context.applicationContext)
        ExternalAssistantTriggerCoordinator.shared.trigger(
            ExternalTriggerTarget.Tier1Intent.Assist(queryText = pendingFlatText.takeIf { it.isNotBlank() })
        )
    }

    private fun launchOrRequestFloatingBubble() {
        if (Settings.canDrawOverlays(context)) {
            FloatingAssistBubbleService.start(context.applicationContext)
            overlay?.previewView?.text = "Floating bubble started"
            finish()
            return
        }
        val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:${context.packageName}"))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivityFromSession(intent)
        finish()
    }

    private fun openAccessibilitySettingsFromSession() {
        startActivityFromSession(
            Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        )
        finish()
    }

    private fun launchAssistActivity() {
        val intent = Intent(context, MainActivity::class.java).apply {
            action = Intent.ACTION_ASSIST
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            putExtra(EXTRA_ASSIST_LAUNCH, true)
            if (pendingFlatText.isNotBlank()) putExtra(EXTRA_ASSIST_TEXT, pendingFlatText)
        }
        startActivityFromSession(intent)
        finish()
    }

    private fun startActivityFromSession(intent: Intent) {
        runCatching { startAssistantActivity(intent) }.onFailure { runCatching { context.startActivity(intent) } }
    }

    private fun resolveFallbackName(): String =
        runCatching { context.getString(R.string.app_name) }.getOrDefault("Assistant")

    companion object {
        const val EXTRA_ASSIST_LAUNCH = "com.madhumangal.EXTRA_ASSIST_LAUNCH"
        const val EXTRA_ASSIST_TEXT = "com.madhumangal.EXTRA_ASSIST_TEXT"
        const val EXTRA_SILENT_MODE = "com.madhumangal.EXTRA_SILENT_MODE"
        private const val ARG_SILENT_MODE = "silent_mode"
        private const val ARG_SUPPRESS_UI = "suppress_ui"
        private const val ASSIST_MERGE_WINDOW_MS = 280L

        @Volatile
        private var activeInstance: MadhumangalVoiceInteractionSession? = null

        fun hideActiveSessionForExternalApp() {
            activeInstance?.hideSelfForExternalApp()
        }

        internal fun shouldShowOverlay(args: Bundle?, showFlags: Int = 0): Boolean {
            if (args == null) return true
            return !args.getBoolean(EXTRA_SILENT_MODE, false) &&
                !args.getBoolean(ARG_SILENT_MODE, false) &&
                !args.getBoolean(ARG_SUPPRESS_UI, false)
        }

        internal fun extractAssistText(structure: AssistStructure): String =
            AssistStructureTextExtractor.extractFlatText(structure)

        internal fun buildPreviewSummary(result: DualScreenScanResult): String {
            if (result.isEmpty) return "Ready for voice command or screen scan"
            val qrCount = result.qrCodes.size
            val textCount = result.textBlocks.size
            return when {
                qrCount > 0 && textCount > 0 -> "$qrCount QR code(s) & $textCount text block(s) ready"
                qrCount > 0 -> "QR detected: ${result.primaryQrPayload?.take(48).orEmpty()}"
                else -> "$textCount screen text block(s) ready"
            }
        }
    }
}
