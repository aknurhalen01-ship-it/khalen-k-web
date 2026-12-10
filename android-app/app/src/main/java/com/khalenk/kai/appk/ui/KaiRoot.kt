package com.khalenk.kai.appk.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LocalContentColor
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Balance
import androidx.compose.material.icons.outlined.Favorite
import androidx.compose.material.icons.outlined.FolderOpen
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.sp
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.ui.analyzer.AnalyzerScreen
import com.khalenk.kai.appk.ui.analyzer.AnalyzerViewModel
import com.khalenk.kai.appk.ui.archive.ArchiveScreen
import com.khalenk.kai.appk.ui.archive.ArchiveViewModel
import com.khalenk.kai.appk.ui.theme.Kai
import java.io.File

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun KaiRoot(main: MainViewModel, onInstall: (File) -> Unit) {
    val session by main.session.collectAsState()
    val lock by main.lock.collectAsState()
    val update by main.update.collectAsState()
    val download by main.download.collectAsState()
    val donateUrl by main.donateUrl.collectAsState()
    var showTerms by rememberSaveable { mutableStateOf(false) }
    var showDonate by rememberSaveable { mutableStateOf(false) }
    var tab by rememberSaveable { mutableIntStateOf(0) }

    when {
        lock != null -> StartFrame { LockedScreen(onCheck = main::checkUpdatesNow, update = update, onUpdate = main::startUpdate) }
        !session.termsAccepted || showTerms -> StartFrame {
            TermsScreen(
                accepted = session.termsAccepted,
                onAccept = { main.acceptTerms(); showTerms = false },
                onBack = { showTerms = false },
            )
        }
        // v1.0.3: без входа через Google — после принятия условий сразу главный экран (общий бесплатный ключ).
        // v1.0.7: шапка — как .topbar сайта (фон --bg, нижняя граница --line, название 17px / 700), под ней — компактная
        // панель вкладок в стиле .tabs: «ИИ-анализатор», «Мои разборы» (локальный архив Room), «Поддержать проект»
        // (DonationAlerts по donateUrl из version.json; скрыта, если поле там явно пустое) и «Профиль».
        else -> Scaffold(
            containerColor = Kai.Bg,
            topBar = {
                Column(
                    Modifier
                        .background(Kai.Bg)
                        .statusBarsPadding(),
                ) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        // v1.0.8: единый бренд с меню khalen-k.com — «K-Ai APPK (ИИ-анализатор отписок)»
                        Text(stringResource(R.string.app_name), color = Kai.Fg, fontWeight = FontWeight.Bold, fontSize = 17.sp, letterSpacing = (-0.17).sp)
                        Spacer(Modifier.width(6.dp))
                        Text(
                            stringResource(R.string.brand_tagline),
                            color = Kai.Muted,
                            fontSize = 13.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.testTag("brand_tagline"),
                        )
                    }
                    TopTabs(
                        tab = tab,
                        onTab = { tab = it },
                        hasUpdate = update != null,
                        onDonate = if (donateUrl != null) ({ showDonate = true }) else null,
                    )
                    HorizontalDivider(color = Kai.Line, thickness = 1.dp)
                }
            },
        ) { padding ->
            Row(Modifier.padding(padding), verticalAlignment = Alignment.Top) {
                val donate: (() -> Unit)? = if (donateUrl != null) ({ showDonate = true }) else null
                when (tab) {
                    0 -> {
                        val vm: AnalyzerViewModel = hiltViewModel()
                        val state by vm.state.collectAsState()
                        AnalyzerScreen(state, vm, onKeyNeeded = main::showKeyDialog, onDonate = donate)
                    }
                    1 -> ArchiveScreen(hiltViewModel<ArchiveViewModel>())
                    else -> ProfileScreen(
                        session = session,
                        update = update,
                        download = download,
                        onRemoveKey = main::removeApiKey,
                        onConnectKey = { main.showKeyDialog(KeyReason.MANUAL) },
                        onLang = main::setLang,
                        onCheckUpdates = main::checkUpdatesNow,
                        onUpdate = main::startUpdate,
                        onInstall = onInstall,
                        onTerms = { showTerms = true },
                        onDonate = donate,
                    )
                }
            }
        }
    }

    session.keyDialog?.let { KeyDialogView(it, main) }
    val url = donateUrl
    if (showDonate && url != null) DonateDialog(url) { showDonate = false }
    val crash by main.crash.collectAsState()
    crash?.let { CrashDialog(it, onClose = main::dismissCrash) }
}

/**
 * Панель вкладок под шапкой — .tabs a сайта: 15px / 500, цвет --muted, отступ 8×14, скругление 10px;
 * активная — цвет --fg, фон --card и рамка 1px --line. Прокручивается по горизонтали на узких экранах.
 * «Поддержать проект» не переключает раздел, а открывает окно добровольной поддержки (DonationAlerts).
 */
@Composable
private fun TopTabs(tab: Int, onTab: (Int) -> Unit, hasUpdate: Boolean, onDonate: (() -> Unit)?) {
    Row(
        Modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .padding(start = 12.dp, end = 12.dp, bottom = 8.dp)
            .testTag("top_tabs"),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        TabLink(Icons.Outlined.Balance, stringResource(R.string.tab_analyze), tab == 0, Modifier.testTag("tab_analyze")) { onTab(0) }
        TabLink(Icons.Outlined.FolderOpen, stringResource(R.string.tab_archive), tab == 1, Modifier.testTag("tab_archive")) { onTab(1) }
        if (onDonate != null) {
            TabLink(Icons.Outlined.Favorite, stringResource(R.string.donate_chip), false, Modifier.testTag("tab_donate"), iconTint = Kai.Err, onClick = onDonate)
        }
        TabLink(Icons.Outlined.Person, stringResource(R.string.tab_profile), tab == 2, Modifier.testTag("tab_profile"), dot = hasUpdate) { onTab(2) }
    }
}

@Composable
private fun TabLink(
    icon: ImageVector,
    label: String,
    active: Boolean,
    modifier: Modifier = Modifier,
    iconTint: Color? = null,
    dot: Boolean = false,
    onClick: () -> Unit,
) {
    val color = if (active) Kai.Fg else Kai.Muted
    Row(
        modifier
            .clip(Kai.ButtonShape)
            .then(if (active) Modifier.background(Kai.Card).border(1.dp, Kai.Line, Kai.ButtonShape) else Modifier)
            .clickable(role = Role.Tab, onClick = onClick)
            .semantics { selected = active }
            .padding(horizontal = 14.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, contentDescription = null, tint = iconTint ?: color, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(8.dp))
        Text(label, color = color, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 1)
        if (dot) {
            Spacer(Modifier.width(6.dp))
            Box(
                Modifier
                    .size(8.dp)
                    .background(Kai.Accent, CircleShape),
            )
        }
    }
}

/**
 * Рамка стартовых экранов (условия, вход, остановка) — они рисуются без Scaffold: тёмный фон, светлый цвет
 * содержимого и отступы от строки состояния, навигации и клавиатуры (приложение работает edge-to-edge).
 */
@Composable
private fun StartFrame(content: @Composable () -> Unit) {
    Box(
        Modifier
            .fillMaxSize()
            .background(Kai.Bg)
            .safeDrawingPadding(),
    ) {
        CompositionLocalProvider(LocalContentColor provides Kai.Fg) { content() }
    }
}
