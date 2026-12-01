<script setup>
import { t, setLocale, elementLocale } from './i18n'

import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { invoke } from './bridge'
import AboutPage from './components/AboutPage.vue'
import AppSidebar from './components/AppSidebar.vue'
import CustomDataPage from './components/CustomDataPage.vue'
import DevicePage from './components/DevicePage.vue'
import GlobalLoadingOverlay from './components/GlobalLoadingOverlay.vue'
import LogsPage from './components/LogsPage.vue'
import MarketPage from './components/MarketPage.vue'
import NetworkPage from './components/NetworkPage.vue'
import SettingsPage from './components/SettingsPage.vue'
import StylesPage from './components/StylesPage.vue'
import UpdatePage from './components/UpdatePage.vue'

const loading = ref(true)
const saving = ref(false)
const initialPage = new URLSearchParams(window.location.search).get('page')
const activePage = ref(['settings', 'device', 'network', 'styles', 'data', 'market', 'update', 'logs', 'about'].includes(initialPage) ? initialPage : 'settings')
const metadata = reactive({
  applicationName: 'OmniWatch',
  platform: '',
  version: 'development',
  styles: [],
  taskNames: {},
  defaultTasks: [],
  customDataPanels: [],
  dataDirectory: '',
  about: {
    author: '',
    wechat: '',
    repository: '',
    qrDataUrl: '',
    qqGroup: '1109488330',
    qqGroupQrDataUrl: '',
  },
})
const settings = reactive({})
const device = reactive({ connected: null })
let deviceRefreshTimer = null
let deviceRefreshPending = false

const menuItems = computed(() => [
  ['settings', t('ui.settings'), 'Setting', t('ui.configure_display_collection_connections_and_task_intervals')],
  ['device', t('ui.devices'), 'Monitor', t('ui.view_device_status_and_manage_firmware_and_sdk_updates')],
  ['network', t('ui.wireless_clients'), 'Connection', t('ui.manage_wi_fi_profiles_connection_priorities_and_client_access')],
  ['styles', t('ui.screen_styles'), 'Brush', t('ui.choose_display_and_idle_styles_preview_details_and_manage')],
  ['data', t('ui.plugins'), 'DataAnalysis', t('ui.manage_data_collection_plugins_and_their_settings')],
  ['market', t('ui.plugin_market'), 'Shop', t('ui.browse_download_and_manage_omniwatch_plugins')],
  ['update', t('ui.updates'), 'Upload', t('ui.check_firmware_sdk_and_desktop_application_updates')],
  ['logs', t('ui.logs'), 'Document', t('ui.view_live_application_logs')],
  ['about', t('ui.about'), 'InfoFilled', t('ui.about_this_application')],
])

const pageTitle = computed(
  () => menuItems.value.find((item) => item[0] === activePage.value)?.[1] || '',
)
const pageDescription = computed(
  () => menuItems.value.find((item) => item[0] === activePage.value)?.[3] || '',
)

/**
 * 读取应用首屏数据。
 */
async function bootstrap() {
  loading.value = true
  try {
    const data = await invoke('app.bootstrap')
    Object.assign(metadata, data)
    Object.assign(settings, data.settings)
    setLocale(settings.locale)
    Object.assign(device, data.device)
  } catch (error) {
    ElMessage.error(error?.message || String(error))
  } finally {
    loading.value = false
  }
}

/**
 * 静默刷新全局设备连接状态，确保侧边栏与后台实时状态一致。
 */
async function refreshDeviceStatus() {
  if (deviceRefreshPending) return
  deviceRefreshPending = true
  try {
    const latestDevice = await invoke('device.status')
    Object.assign(device, latestDevice || { connected: null })
  } catch {
    // 后台进程短暂切换时保留最近一次状态，下一轮自动重试。
  } finally {
    deviceRefreshPending = false
  }
}

/**
 * 保存所有设置并由 Python 桥接层热更新后台工作进程。
 */
async function saveSettings() {
  saving.value = true
  try {
    await invoke('settings.save', {
      settings: JSON.parse(JSON.stringify(settings)),
    })
    setLocale(settings.locale)
    ElMessage.success(t('ui.settings_saved_and_applied'))
  } catch (error) {
    ElMessage.error(error?.message || String(error))
  } finally {
    saving.value = false
  }
}

/**
 * 切换当前功能页面。
 */
function navigate(page) {
  activePage.value = page
}

/**
 * 更新设备返回的样式目录。
 */
function updateStyleCatalog(catalog) {
  if (!Array.isArray(catalog)) return
  metadata.styles = catalog
  settings.styles = catalog
}

/**
 * 响应托盘菜单对已打开窗口的导航请求。
 */
function handleExternalNavigation(event) {
  navigate(event.detail || 'settings')
}

/**
 * 实时采用设备物理按键选择的屏幕样式。
 */
function handleDeviceConfigChange(event) {
  const key = String(event.detail?.key || '').trim()
  if (key && Object.prototype.hasOwnProperty.call(settings, key)) {
    settings[key] = event.detail.value
  }
}

onMounted(async () => {
  window.__omniwatchConfigChangeReady = true
  window.addEventListener('omniwatch:navigate', handleExternalNavigation)
  window.addEventListener('omniwatch:config-change', handleDeviceConfigChange)
  await bootstrap()
  deviceRefreshTimer = window.setInterval(refreshDeviceStatus, 1000)
})

onBeforeUnmount(() => {
  window.__omniwatchConfigChangeReady = false
  window.removeEventListener('omniwatch:navigate', handleExternalNavigation)
  window.removeEventListener('omniwatch:config-change', handleDeviceConfigChange)
  if (deviceRefreshTimer !== null) window.clearInterval(deviceRefreshTimer)
})
</script>

<template>
  <el-config-provider :locale="elementLocale">
  <GlobalLoadingOverlay />
  <el-container class="shell" v-loading="loading">
    <AppSidebar
      :active-page="activePage"
      :application-name="metadata.applicationName"
      :version="metadata.version"
      :device="device"
      :menu-items="menuItems"
      @navigate="navigate"
    />

    <el-container>
      <el-header v-if="activePage !== 'market'" class="topbar">
        <div>
          <h1>{{ pageTitle }}</h1>
          <p>{{ pageDescription }}</p>
        </div>
        <el-button circle @click="bootstrap">
          <el-icon><Refresh /></el-icon>
        </el-button>
      </el-header>

      <el-main class="content" :class="{ 'market-content': activePage === 'market' }">
        <SettingsPage
          :device="device"
          v-if="activePage === 'settings'"
          :metadata="metadata"
          :settings="settings"
          :saving="saving"
          @save="saveSettings"
        />
        <DevicePage
          v-else-if="activePage === 'device'"
          :device="device"
          :settings="settings"
          :saving="saving"
          @save="saveSettings"
        />
        <NetworkPage v-else-if="activePage === 'network'" />
        <StylesPage
          v-else-if="activePage === 'styles'"
          :styles="metadata.styles"
          :settings="settings"
          :saving="saving"
          @save="saveSettings"
          @catalog-updated="updateStyleCatalog"
        />
        <CustomDataPage
          v-else-if="activePage === 'data'"
          @plugins-changed="bootstrap"
          @catalog-updated="updateStyleCatalog"
        />
        <MarketPage
          v-else-if="activePage === 'market'"
          :application-version="metadata.version"
          :configured-url="settings.market_url"
        />
        <UpdatePage v-else-if="activePage === 'update'" :device="device" :application-version="metadata.version" :platform="metadata.platform" />
        <LogsPage v-else-if="activePage === 'logs'" />
        <AboutPage v-else :metadata="metadata" :settings="settings" />
      </el-main>
    </el-container>
  </el-container>
  </el-config-provider>
</template>
