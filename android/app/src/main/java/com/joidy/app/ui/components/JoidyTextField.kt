package com.joidy.app.ui.components

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.VisualTransformation
import com.joidy.app.ui.theme.JoidyRadius
import com.joidy.app.ui.theme.joidy

/**
 * Text field (#2797) — the web `.input`: `--elevated` background, 1px
 * `--border` hairline, `--r` radius, `--xp-2` focus ring, `--text-muted`
 * placeholder. Wraps M3 `OutlinedTextField` with the token defaults so call
 * sites stay one line.
 */
@Composable
fun JoidyTextField(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    readOnly: Boolean = false,
    label: @Composable (() -> Unit)? = null,
    placeholder: @Composable (() -> Unit)? = null,
    leadingIcon: @Composable (() -> Unit)? = null,
    trailingIcon: @Composable (() -> Unit)? = null,
    supportingText: @Composable (() -> Unit)? = null,
    isError: Boolean = false,
    visualTransformation: VisualTransformation = VisualTransformation.None,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    keyboardActions: KeyboardActions = KeyboardActions.Default,
    /** Overrides the default bodyMedium style — e.g. a mono face for the
     *  markdown editor (#2795). */
    textStyle: TextStyle = MaterialTheme.typography.bodyMedium,
    singleLine: Boolean = false,
    maxLines: Int = if (singleLine) 1 else Int.MAX_VALUE,
    minLines: Int = 1,
) {
    val tokens = joidy()
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        modifier = modifier,
        enabled = enabled,
        readOnly = readOnly,
        textStyle = textStyle,
        label = label,
        placeholder = placeholder,
        leadingIcon = leadingIcon,
        trailingIcon = trailingIcon,
        supportingText = supportingText,
        isError = isError,
        visualTransformation = visualTransformation,
        keyboardOptions = keyboardOptions,
        keyboardActions = keyboardActions,
        singleLine = singleLine,
        maxLines = maxLines,
        minLines = minLines,
        shape = RoundedCornerShape(JoidyRadius.R),
        colors = OutlinedTextFieldDefaults.colors(
            focusedContainerColor = tokens.elevated,
            unfocusedContainerColor = tokens.elevated,
            disabledContainerColor = tokens.elevated,
            errorContainerColor = tokens.elevated,
            focusedBorderColor = tokens.accent2,
            unfocusedBorderColor = tokens.border,
            disabledBorderColor = tokens.border,
            errorBorderColor = tokens.error,
            focusedTextColor = tokens.textPrimary,
            unfocusedTextColor = tokens.textPrimary,
            disabledTextColor = tokens.textDisabled,
            errorTextColor = tokens.textPrimary,
            focusedLabelColor = tokens.accent2,
            unfocusedLabelColor = tokens.textMuted,
            disabledLabelColor = tokens.textDisabled,
            errorLabelColor = tokens.error,
            focusedPlaceholderColor = tokens.textMuted,
            unfocusedPlaceholderColor = tokens.textMuted,
            disabledPlaceholderColor = tokens.textDisabled,
            cursorColor = tokens.accent,
            errorCursorColor = tokens.error,
            focusedLeadingIconColor = tokens.textSecondary,
            unfocusedLeadingIconColor = tokens.textMuted,
            focusedTrailingIconColor = tokens.textSecondary,
            unfocusedTrailingIconColor = tokens.textMuted,
            focusedSupportingTextColor = tokens.textMuted,
            unfocusedSupportingTextColor = tokens.textMuted,
            errorSupportingTextColor = tokens.error,
        ),
    )
}
