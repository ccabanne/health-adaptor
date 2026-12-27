package com.dailyreflection.bridge

import android.graphics.Color
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity

class PermissionsRationaleActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (24 * resources.displayMetrics.density).toInt()
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#EEF1E9"))
            setPadding(pad, pad * 2, pad, pad)
        }
        layout.addView(TextView(this).apply {
            text = "Daily Reflection Bridge Privacy Notice"
            textSize = 20f
            setTextColor(Color.parseColor("#202124"))
        })
        layout.addView(TextView(this).apply {
            text = "This personal app reads Sleep (including stages), HRV, Heart Rate, Resting Heart Rate, " +
                "Skin Temperature, Respiratory Rate, Blood Oxygen (SpO2), daily Steps, and Exercises from " +
                "Health Connect solely to pre-fill and archive your own Daily Reflection log. " +
                "Data is never shared with third parties, advertisers, or analytics services."
            textSize = 15f
            setTextColor(Color.parseColor("#5F6368"))
            setPadding(0, pad / 2, 0, 0)
        })
        setContentView(layout)
    }
}
