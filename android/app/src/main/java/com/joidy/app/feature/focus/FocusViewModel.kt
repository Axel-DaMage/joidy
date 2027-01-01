package com.joidy.app.feature.focus

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/** Grant status re-checked on every resume — the user can leave to a system
 *  settings screen and come back, so these are never cached across pauses. */
data class FocusGrants(
    val dnd: Boolean = false,
    val usageAccess: Boolean = false,
    val notifications: Boolean = false,
) {
    val allGranted get() = dnd && usageAccess && notifications
}

class FocusViewModel(private val controller: FocusController) : ViewModel() {

    val state = controller.state

    private val _grants = MutableStateFlow(FocusGrants())
    val grants: StateFlow<FocusGrants> = _grants

    init {
        // Session restore on app (re)open — also adopts sessions started on
        // the web/desktop client.
        viewModelScope.launch { controller.restoreOnAppStart() }
    }

    fun refreshGrants(context: Context) {
        _grants.value = FocusGrants(
            dnd = FocusPermissions.hasDndAccess(context),
            usageAccess = FocusPermissions.hasUsageAccess(context),
            notifications = FocusPermissions.hasNotifications(context),
        )
        viewModelScope.launch { controller.refresh() }
    }

    fun start(plannedMinutes: Int) {
        viewModelScope.launch { controller.start(plannedMinutes) }
    }

    fun finishCompleted() {
        viewModelScope.launch { controller.finish(FocusController.STATUS_COMPLETED) }
    }

    fun confirmAbandon() {
        viewModelScope.launch { controller.confirmAbandon() }
    }

    fun dismissAbandon() = controller.dismissAbandon()

    fun requestAbandon() = controller.requestAbandonConfirm()

    fun togglePause() {
        val paused = state.value.active?.paused ?: return
        viewModelScope.launch { controller.setPaused(!paused) }
    }

    fun imBack() {
        viewModelScope.launch { controller.markReturned() }
    }

    fun addAllowlist(packageName: String) {
        viewModelScope.launch { controller.addAllowlist(packageName) }
    }

    fun removeAllowlist(packageName: String) {
        viewModelScope.launch { controller.removeAllowlist(packageName) }
    }

    fun dismissFinished() = controller.dismissFinished()

    fun dismissError() = controller.dismissError()
}
