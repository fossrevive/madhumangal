package com.madhumangal.assist

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.madhumangal.audio.AssistantSpeaker
import com.madhumangal.audio.AssistantTranscriptEntry

internal class VoiceInteractionSessionOverlay(
    val root: View,
    val titleView: TextView,
    val statusView: TextView,
    val previewView: TextView,
    val waveformView: AssistantWaveformView,
    val muteMicButton: TextView,
    val stopListeningButton: TextView,
    val interruptButton: TextView,
    val historyScrollView: ScrollView,
    val historyTextView: TextView,
    val accessibilityButton: TextView
) {
    private var autoScrollEnabled = true

    fun updateAccessibilityPrompt(accessibilityEnabled: Boolean) {
        accessibilityButton.visibility = if (accessibilityEnabled) View.GONE else View.VISIBLE
    }

    init {
        historyScrollView.setOnScrollChangeListener { _, _, scrollY, _, _ ->
            val child = historyScrollView.getChildAt(0) ?: return@setOnScrollChangeListener
            val distanceFromBottom = child.height - (historyScrollView.height + scrollY)
            autoScrollEnabled = distanceFromBottom <= 32
        }
    }

    fun updateMicControls(isCapturing: Boolean, isMuted: Boolean, isInterruptible: Boolean = false) {
        val density = root.resources.displayMetrics.density
        muteMicButton.text = if (isMuted) "Unmute Mic" else "Mute Mic"
        muteMicButton.isEnabled = isCapturing
        muteMicButton.alpha = if (isCapturing) 1f else 0.45f
        muteMicButton.background = assistPillDrawable(
            fillHex = if (isMuted) "#44F59E0B" else "#332563EB",
            strokeHex = if (isMuted) "#AAF59E0B" else "#6660A5FA",
            density = density
        )
        muteMicButton.setTextColor(Color.parseColor(if (isMuted) "#FDE68A" else "#E0F2FE"))

        stopListeningButton.text = if (isCapturing) "Stop Listening" else "Start Listening"
        stopListeningButton.isEnabled = true
        stopListeningButton.alpha = 1f
        stopListeningButton.background = assistPillDrawable(
            fillHex = if (isCapturing) "#44EF4444" else "#3310B981",
            strokeHex = if (isCapturing) "#88EF4444" else "#8810B981",
            density = density
        )
        stopListeningButton.setTextColor(Color.parseColor(if (isCapturing) "#FECACA" else "#A7F3D0"))

        interruptButton.text = "Interrupt"
        interruptButton.isEnabled = isInterruptible
        interruptButton.alpha = if (isInterruptible) 1f else 0.45f
        interruptButton.background = assistPillDrawable(
            fillHex = if (isInterruptible) "#55F59E0B" else "#22475569",
            strokeHex = if (isInterruptible) "#AAF59E0B" else "#4464748B",
            density = density
        )
        interruptButton.setTextColor(Color.parseColor(if (isInterruptible) "#FEF3C7" else "#94A3B8"))
    }

    fun showOverlay() {
        root.visibility = View.VISIBLE
        root.alpha = 1f
        root.requestLayout()
    }

    fun hideOverlay() {
        root.visibility = View.GONE
    }

    fun updateStatus(
        hasMicPermission: Boolean,
        isRunning: Boolean,
        isMicMuted: Boolean,
        isBotSpeaking: Boolean,
        isAiThinking: Boolean,
        isSpeechDetected: Boolean
    ) {
        statusView.text = resolveAssistantStatusText(
            hasMicPermission = hasMicPermission,
            isRunning = isRunning,
            isMicMuted = isMicMuted,
            isBotSpeaking = isBotSpeaking,
            isAiThinking = isAiThinking,
            isSpeechDetected = isSpeechDetected
        )
        updateMicControls(
            isCapturing = isRunning,
            isMuted = isMicMuted,
            isInterruptible = isBotSpeaking || isAiThinking
        )
    }

    fun renderConversationHistory(entries: List<AssistantTranscriptEntry>, botName: String) {
        if (entries.isEmpty()) {
            historyTextView.text = "Session transcript will appear here as you speak…"
            historyTextView.setTextColor(Color.parseColor("#64748B"))
            return
        }
        historyTextView.setTextColor(Color.parseColor("#E2E8F0"))
        historyTextView.text = formatConversationTranscript(entries, botName)
        if (autoScrollEnabled) {
            historyScrollView.post {
                if (autoScrollEnabled) {
                    historyScrollView.fullScroll(View.FOCUS_DOWN)
                }
            }
        }
    }
    companion object {
        fun build(
            context: Context,
            initialTitle: String,
            onClose: () -> Unit,
            onToggleMuteMic: () -> Unit = {},
            onStopListening: () -> Unit = {},
            onInterruptAi: () -> Unit = {},
            onScreenCapture: () -> Unit,
            onScreenRecord: () -> Unit,
            onStartBubble: () -> Unit = {},
            onExternalAssist: () -> Unit = {},
            onOpenApp: () -> Unit,
            onOpenAccessibilitySettings: () -> Unit = {}
        ): VoiceInteractionSessionOverlay {
            val density = context.resources.displayMetrics.density
            val root = BackDismissFrameLayout(context, onClose).apply {
                layoutParams = FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT,
                    FrameLayout.LayoutParams.MATCH_PARENT
                )
                setOnClickListener { onClose() }
            }

            val card = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                val margin = (16 * density).toInt()
                val pad = (16 * density).toInt()
                layoutParams = FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT,
                    FrameLayout.LayoutParams.WRAP_CONTENT,
                    Gravity.BOTTOM
                ).apply { setMargins(margin, margin, margin, margin * 2) }
                background = GradientDrawable().apply {
                    setColor(Color.parseColor("#F2141820"))
                    cornerRadius = 24 * density
                    setStroke((1 * density).toInt(), Color.parseColor("#6693C5FD"))
                }
                setPadding(pad, pad, pad, pad)
                isClickable = true
            }

            val title = TextView(context).apply {
                text = initialTitle
                setTextColor(Color.WHITE)
                textSize = 17f
                setTypeface(typeface, Typeface.BOLD)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            val closeBtn = TextView(context).apply {
                text = "✕"
                setTextColor(Color.parseColor("#CBD5E1"))
                textSize = 18f
                setPadding((10 * density).toInt(), (4 * density).toInt(), (10 * density).toInt(), (4 * density).toInt())
                contentDescription = "Close assistant"
                setOnClickListener { onClose() }
            }
            val header = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                addView(title)
                addView(closeBtn)
            }
            card.addView(header)

            val status = TextView(context).apply {
                text = "Mic inactive"
                setTextColor(Color.parseColor("#93C5FD"))
                textSize = 14f
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                setPadding(0, (8 * density).toInt(), 0, (4 * density).toInt())
            }
            card.addView(status)

            val waveform = AssistantWaveformView(context).apply {
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    (52 * density).toInt()
                ).apply { setMargins(0, (4 * density).toInt(), 0, (8 * density).toInt()) }
            }
            card.addView(waveform)

            val muteBtn = assistActionChip(context, "Mute Mic", density, onToggleMuteMic)
            val stopBtn = TextView(context).apply {
                text = "Stop Listening"
                setTextColor(Color.parseColor("#FECACA"))
                textSize = 13f
                setTypeface(typeface, Typeface.BOLD)
                setPadding((12 * density).toInt(), (8 * density).toInt(), (12 * density).toInt(), (8 * density).toInt())
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { setMargins(0, 0, (8 * density).toInt(), 0) }
                background = assistPillDrawable("#44EF4444", "#88EF4444", density)
                setOnClickListener { onStopListening() }
            }
            val interruptBtn = TextView(context).apply {
                text = "Interrupt"
                setTextColor(Color.parseColor("#94A3B8"))
                textSize = 13f
                setTypeface(typeface, Typeface.BOLD)
                isEnabled = false
                alpha = 0.45f
                setPadding((12 * density).toInt(), (8 * density).toInt(), (12 * density).toInt(), (8 * density).toInt())
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                )
                background = assistPillDrawable("#22475569", "#4464748B", density)
                setOnClickListener { onInterruptAi() }
            }
            val micControlsRow = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.START
                setPadding(0, 0, 0, (8 * density).toInt())
                addView(muteBtn)
                addView(stopBtn)
                addView(interruptBtn)
            }
            card.addView(micControlsRow)

            val historyText = TextView(context).apply {
                text = "Session transcript will appear here as you speak…"
                setTextColor(Color.parseColor("#64748B"))
                textSize = 13f
                setLineSpacing(2f * density, 1.1f)
                setTextIsSelectable(true)
            }
            val historyScroll = ScrollView(context).apply {
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    (150 * density).toInt()
                ).apply { setMargins(0, 0, 0, (8 * density).toInt()) }
                val pad = (10 * density).toInt()
                setPadding(pad, pad, pad, pad)
                background = GradientDrawable().apply {
                    setColor(Color.parseColor("#CC0B101B"))
                    cornerRadius = 14 * density
                    setStroke((1 * density).toInt(), Color.parseColor("#33475569"))
                }
                isVerticalScrollBarEnabled = true
                addView(historyText)
            }
            card.addView(historyScroll)

            val preview = TextView(context).apply {
                text = "Ready for voice command or screen scan"
                setTextColor(Color.parseColor("#94A3B8"))
                textSize = 12f
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                setPadding(0, 0, 0, (10 * density).toInt())
            }
            card.addView(preview)

            val a11yBtn = assistActionChip(context, "Enable Accessibility", density, onOpenAccessibilitySettings)
            val actions = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.START
                addView(assistActionChip(context, "Screen Capture", density, onScreenCapture))
                addView(assistActionChip(context, "Screen Record", density, onScreenRecord))
                addView(assistActionChip(context, "Start Bubble", density, onStartBubble))
                addView(assistActionChip(context, "Open App", density, onOpenApp))
                addView(a11yBtn)
            }
            val actionScroll = HorizontalScrollView(context).apply {
                isHorizontalScrollBarEnabled = false
                addView(actions)
            }
            card.addView(actionScroll)
            root.addView(card)

            return VoiceInteractionSessionOverlay(
                root = root,
                titleView = title,
                statusView = status,
                previewView = preview,
                waveformView = waveform,
                muteMicButton = muteBtn,
                stopListeningButton = stopBtn,
                interruptButton = interruptBtn,
                historyScrollView = historyScroll,
                historyTextView = historyText,
                accessibilityButton = a11yBtn
            )
        }

        internal fun resolveAssistantStatusText(
            hasMicPermission: Boolean,
            isRunning: Boolean,
            isMicMuted: Boolean,
            isBotSpeaking: Boolean,
            isAiThinking: Boolean,
            isSpeechDetected: Boolean
        ): String = when {
            !hasMicPermission -> "Mic permission required"
            !isRunning -> "Stopped — mic released"
            isMicMuted -> "Mic muted"
            isBotSpeaking -> "Speaking… (speak to interrupt)"
            isAiThinking -> "Thinking…"
            isSpeechDetected -> "Hearing speech…"
            else -> "Listening…"
        }

        internal fun formatConversationTranscript(
            entries: List<AssistantTranscriptEntry>,
            botName: String
        ): String {
            val resolvedBot = botName.trim().ifBlank { "Assistant" }
            return entries.joinToString("\n\n") { entry ->
                val label = when (entry.speaker) {
                    AssistantSpeaker.USER -> if (entry.isPartial) "You (live)" else "You"
                    AssistantSpeaker.ASSISTANT -> resolvedBot
                }
                "$label: ${entry.text}"
            }
        }

    }
}
