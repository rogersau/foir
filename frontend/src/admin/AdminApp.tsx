/**
 * FOIR Admin Console.
 *
 * A Preact + TypeScript port of `app/static/admin.html` and
 * `app/static/admin.js` with identical markup, CSS classes, IDs, copy and
 * behaviour: theme toggle, first-time setup / login gate, system settings,
 * book sources, T3 Code bridge, change requests, paired devices, and the
 * admin password form.
 */

import { Fragment } from "preact";
import { useCallback, useEffect, useRef, useState } from "preact/hooks";

import { apiClient } from "../api/client";
import type {
  AdminChangeRequest,
  AdminSettings,
  AdminStatus,
  AdminUser,
  AuthDevicesResponse,
  ChangeRequestDiff,
  HardcoverStatus,
  LibgenStatus,
  PairCodeResponse,
  ResolvedTheme,
  SettingsUpdate,
  SourceInfo,
  ThemePreference,
  ZlibCliStatus,
} from "../api/types";
import { THEME_META_COLORS, THEME_STORAGE_KEY } from "../lib/constants";
import { LibraryHealthPanel } from "./LibraryHealthPanel";

/* ------------------------------------------------------------------ */
/* Theme helpers (mirrors admin.js)                                     */
/* ------------------------------------------------------------------ */

function getSystemTheme(): ResolvedTheme {
  return typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

function getThemePreference(): ThemePreference {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // ignore storage errors
  }
  return "device";
}

function applyTheme(
  pref: ThemePreference,
  { persist = true }: { persist?: boolean } = {},
): ResolvedTheme {
  const normalized: ThemePreference =
    pref === "light" || pref === "dark" ? pref : "device";
  if (persist) {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, normalized);
    } catch {
      // ignore storage errors
    }
  }
  const effective: ResolvedTheme =
    normalized === "device" ? getSystemTheme() : normalized;
  document.documentElement.setAttribute("data-theme", effective);
  const meta = document.getElementById("theme-color-meta");
  if (meta) meta.setAttribute("content", THEME_META_COLORS[effective]);
  return effective;
}

/* ------------------------------------------------------------------ */
/* Small helpers                                                        */
/* ------------------------------------------------------------------ */

interface BannerMessage {
  msg: string;
  error: boolean;
}

function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return String(err);
}

function formatZlibStatus(status: ZlibCliStatus): string {
  if (!status.enabled) return "Disabled.";
  if (!status.binary) return `Binary not found (${status.binary || "zlib"}).`;
  return `✓ Ready (${status.binary}${status.version ? ` · ${status.version}` : ""})`;
}

function formatLibgenStatus(status: LibgenStatus): string {
  if (!status.enabled) return "Disabled.";
  return `✓ ${status.detail}`;
}

/* ------------------------------------------------------------------ */
/* Settings form state                                                  */
/* ------------------------------------------------------------------ */

interface SettingsFormState {
  llm_provider: string;
  openai_api_key: string;
  openai_base_url: string;
  openai_model: string;
  anthropic_api_key: string;
  anthropic_model: string;
  gemini_api_key: string;
  gemini_model: string;
  ollama_base_url: string;
  ollama_model: string;
  hardcover_api_key: string;
  opds_url: string;
  opds_username: string;
  opds_password: string;
  zlib_cli_enabled: boolean;
  zlib_cli_path: string;
  zlib_cli_language: string;
  libgen_enabled: boolean;
  libgen_mirrors: string;
  libgen_language: string;
  epub_formatting_check: string;
  kindle_email: string;
  nightmail_api_key: string;
  nightmail_base_url: string;
  nightmail_from_email: string;
  smtp_host: string;
  smtp_port: string;
  smtp_username: string;
  smtp_password: string;
  smtp_from_email: string;
  t3_bridge_url: string;
  t3_bridge_token: string;
  t3_provider: string;
  t3_model: string;
}

const EMPTY_SETTINGS_FORM: SettingsFormState = {
  llm_provider: "auto",
  openai_api_key: "",
  openai_base_url: "",
  openai_model: "",
  anthropic_api_key: "",
  anthropic_model: "",
  gemini_api_key: "",
  gemini_model: "",
  ollama_base_url: "",
  ollama_model: "",
  hardcover_api_key: "",
  opds_url: "",
  opds_username: "",
  opds_password: "",
  zlib_cli_enabled: true,
  zlib_cli_path: "",
  zlib_cli_language: "english",
  libgen_enabled: true,
  libgen_mirrors: "",
  libgen_language: "english",
  epub_formatting_check: "prefer_clean",
  kindle_email: "",
  nightmail_api_key: "",
  nightmail_base_url: "https://nightmail.dev",
  nightmail_from_email: "",
  smtp_host: "",
  smtp_port: "587",
  smtp_username: "",
  smtp_password: "",
  smtp_from_email: "",
  t3_bridge_url: "",
  t3_bridge_token: "",
  t3_provider: "",
  t3_model: "",
};

function settingsToForm(settings: AdminSettings): SettingsFormState {
  return {
    llm_provider: settings.llm_provider || "auto",
    openai_api_key: "",
    openai_base_url: settings.openai_base_url || "",
    openai_model: settings.openai_model || "",
    anthropic_api_key: "",
    anthropic_model: settings.anthropic_model || "",
    gemini_api_key: "",
    gemini_model: settings.gemini_model || "",
    ollama_base_url: settings.ollama_base_url || "",
    ollama_model: settings.ollama_model || "",
    hardcover_api_key: "",
    opds_url: settings.opds_url || "",
    opds_username: settings.opds_username || "",
    opds_password: "",
    zlib_cli_enabled: settings.zlib_cli_enabled !== false,
    zlib_cli_path: settings.zlib_cli_path || "",
    zlib_cli_language: settings.zlib_cli_language || "english",
    libgen_enabled: settings.libgen_enabled !== false,
    libgen_mirrors: settings.libgen_mirrors || "",
    libgen_language: settings.libgen_language || "english",
    epub_formatting_check: settings.epub_formatting_check || "prefer_clean",
    kindle_email: settings.kindle_email || "",
    nightmail_api_key: "",
    nightmail_base_url: settings.nightmail_base_url || "https://nightmail.dev",
    nightmail_from_email: settings.nightmail_from_email || "",
    smtp_host: settings.smtp_host || "",
    smtp_port: String(settings.smtp_port || 587),
    smtp_username: settings.smtp_username || "",
    smtp_password: "",
    smtp_from_email: settings.smtp_from_email || "",
    t3_bridge_url: settings.t3_bridge_url || "",
    t3_bridge_token: "",
    t3_provider: settings.t3_provider || "",
    t3_model: settings.t3_model || "",
  };
}

/* ------------------------------------------------------------------ */
/* Component                                                            */
/* ------------------------------------------------------------------ */

export function AdminApp() {
  const [theme, setTheme] = useState<ResolvedTheme>(() => {
    const preference = getThemePreference();
    return preference === "device" ? getSystemTheme() : preference;
  });
  const [adminStatus, setAdminStatus] = useState<AdminStatus | null>(null);
  const [authBanner, setAuthBanner] = useState<BannerMessage | null>(null);
  const [adminBanner, setAdminBanner] = useState<BannerMessage | null>(null);
  const [toast, setToast] = useState<BannerMessage | null>(null);

  const [loginPassword, setLoginPassword] = useState("");
  const [setupPassword, setSetupPassword] = useState("");
  const [setupConfirm, setSetupConfirm] = useState("");

  const [settingsSnapshot, setSettingsSnapshot] = useState<AdminSettings | null>(null);
  const [form, setForm] = useState<SettingsFormState>(EMPTY_SETTINGS_FORM);
  const [sources, setSources] = useState<SourceInfo[]>([]);
  const [zlibStatusText, setZlibStatusText] = useState("Checking the zlib CLI…");
  const [libgenStatusText, setLibgenStatusText] = useState("Checking LibGen mirrors…");
  const [hardcoverStatusText, setHardcoverStatusText] = useState<string | null>(null);
  const [t3StatusText, setT3StatusText] = useState("Checking T3 Code bridge…");
  const [testingHardcover, setTestingHardcover] = useState(false);
  const [testingT3, setTestingT3] = useState(false);

  const [changeRequests, setChangeRequests] = useState<AdminChangeRequest[] | null>(null);
  const [changeRequestsError, setChangeRequestsError] = useState<string | null>(null);
  const [requestDiffs, setRequestDiffs] = useState<Record<number, ChangeRequestDiff | null>>({});
  const [diffLoadingId, setDiffLoadingId] = useState<number | null>(null);
  const [diffErrors, setDiffErrors] = useState<Record<number, string>>({});
  const [gitBusyId, setGitBusyId] = useState<number | null>(null);
  const [gitActionError, setGitActionError] = useState<Record<number, string>>({});

  const [pairedDevices, setPairedDevices] = useState<AuthDevicesResponse | null>(null);
  const [deviceStatusText, setDeviceStatusText] = useState("Checking device pairing status…");
  const [pairLabel, setPairLabel] = useState("");
  const [pairUserId, setPairUserId] = useState<number | null>(null);
  const [generatedPair, setGeneratedPair] = useState<PairCodeResponse | null>(null);
  const [generatingPair, setGeneratingPair] = useState(false);

  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [addReaderOpen, setAddReaderOpen] = useState(false);
  const [newReaderName, setNewReaderName] = useState("");
  const [newReaderNote, setNewReaderNote] = useState("");
  const [newReaderFrom, setNewReaderFrom] = useState("");
  const [newReaderNeedsApproval, setNewReaderNeedsApproval] = useState(true);
  const [newReaderDailyLimit, setNewReaderDailyLimit] = useState("3");
  const [creatingReader, setCreatingReader] = useState(false);
  const [createdReader, setCreatedReader] = useState<AdminUser | null>(null);
  const [editingUserId, setEditingUserId] = useState<number | null>(null);
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editGiftNote, setEditGiftNote] = useState("");
  const [editGiftNoteFrom, setEditGiftNoteFrom] = useState("");
  const [editDailyLimit, setEditDailyLimit] = useState("3");
  const [readerBusyId, setReaderBusyId] = useState<number | null>(null);

  const [approvalBusy, setApprovalBusy] = useState<{
    id: number;
    action: "approve" | "decline";
  } | null>(null);
  const [declineReasons, setDeclineReasons] = useState<Record<number, string>>({});

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");

  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback((msg: string, isError = false) => {
    setToast({ msg, error: isError });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => {
      setToast(null);
      toastTimer.current = null;
    }, 3400);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimer.current) clearTimeout(toastTimer.current);
    };
  }, []);

  /* --------------------------- Theme --------------------------- */

  useEffect(() => {
    setTheme(applyTheme(getThemePreference(), { persist: false }));

    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return undefined;
    }
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onSystemChange = () => {
      if (getThemePreference() === "device") {
        setTheme(applyTheme("device", { persist: false }));
      }
    };
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", onSystemChange);
      return () => mq.removeEventListener("change", onSystemChange);
    }
    if (typeof mq.addListener === "function") {
      mq.addListener(onSystemChange);
      return () => mq.removeListener(onSystemChange);
    }
    return undefined;
  }, []);

  const toggleTheme = () => {
    const next: ResolvedTheme =
      document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    setTheme(applyTheme(next));
  };

  /* --------------------------- Loaders --------------------------- */

  const refreshAuthStatus = useCallback(async () => {
    try {
      const status = await apiClient.admin.status();
      setAdminStatus(status);
    } catch (err) {
      setAdminStatus({
        password_configured: true,
        password_source: "none",
        authenticated: false,
      });
      setAuthBanner({ msg: errorMessage(err), error: true });
    }
  }, []);

  const refreshZlibStatus = useCallback(async () => {
    try {
      const status = await apiClient.sources.zlibCliStatus();
      setZlibStatusText(formatZlibStatus(status));
    } catch (err) {
      setZlibStatusText(`Could not check zlib CLI: ${errorMessage(err)}`);
    }
  }, []);

  const refreshLibgenStatus = useCallback(async () => {
    try {
      const status = await apiClient.sources.libgenStatus();
      setLibgenStatusText(formatLibgenStatus(status));
    } catch (err) {
      setLibgenStatusText(`Could not check LibGen mirrors: ${errorMessage(err)}`);
    }
  }, []);

  const loadChangeRequests = useCallback(async () => {
    try {
      const items = await apiClient.admin.listChangeRequests({ refresh: true, limit: 30 });
      setChangeRequests(items);
      setChangeRequestsError(null);
    } catch (err) {
      setChangeRequestsError(errorMessage(err));
    }
  }, []);

  const loadPairedDevices = useCallback(async () => {
    try {
      const data = await apiClient.auth.devices();
      setPairedDevices(data);
      setDeviceStatusText(
        data.auth_enabled
          ? `Device pairing is ON. Paired devices stay signed in for ${data.session_days} days.`
          : "Device pairing is OFF (set DEVICE_AUTH_ENABLED=true in .env for remote access).",
      );
    } catch (err) {
      setDeviceStatusText(`Could not load paired devices: ${errorMessage(err)}`);
    }
  }, []);

  const loadUsers = useCallback(async () => {
    try {
      const list = await apiClient.admin.listUsers();
      setUsers(list);
      setPairUserId((current) => {
        if (current !== null && list.some((user) => user.id === current)) {
          return current;
        }
        const primary = list.find((user) => user.is_primary) || list[0];
        return primary ? primary.id : null;
      });
    } catch (err) {
      setUsers((current) => current ?? []);
      showToast(errorMessage(err), true);
    }
  }, [showToast]);

  const refreshT3Status = useCallback(async () => {
    try {
      const status = await apiClient.changeRequests.status();
      const branchSuffix = status.wishes_branch ? ` · branch: ${status.wishes_branch}` : "";
      setT3StatusText(
        status.reachable
          ? `✓ ${status.detail || "Connected to T3 Code"}${branchSuffix}`
          : `✗ ${status.detail || "Not reachable"}`,
      );
    } catch (err) {
      setT3StatusText(`✗ ${errorMessage(err)}`);
    }
  }, []);

  const handleToggleDiff = async (requestId: number) => {
    if (requestDiffs[requestId]) {
      setRequestDiffs((prev) => ({ ...prev, [requestId]: null }));
      return;
    }
    setDiffLoadingId(requestId);
    setDiffErrors((prev) => ({ ...prev, [requestId]: "" }));
    try {
      const diff = await apiClient.admin.getChangeRequestDiff(requestId);
      setRequestDiffs((prev) => ({ ...prev, [requestId]: diff }));
    } catch (err) {
      setDiffErrors((prev) => ({ ...prev, [requestId]: errorMessage(err) }));
    } finally {
      setDiffLoadingId((cur) => (cur === requestId ? null : cur));
    }
  };

  const handleRevertRequest = async (item: AdminChangeRequest) => {
    const shortSha = item.commit_sha ? item.commit_sha.slice(0, 8) : "";
    const ok = window.confirm(
      `Revert "${item.title || `Wish #${item.id}`}" (${shortSha}) on ${item.git_branch || "wishes"} and rebuild FOIR?`,
    );
    if (!ok) return;
    setGitBusyId(item.id);
    setGitActionError((prev) => ({ ...prev, [item.id]: "" }));
    try {
      const res = await apiClient.admin.revertChangeRequest(item.id);
      setChangeRequests((prev) =>
        prev ? prev.map((r) => (r.id === item.id ? res.request : r)) : prev,
      );
      showToast(res.message || "Reverted change and restarting FOIR…");
    } catch (err) {
      const msg = errorMessage(err);
      setGitActionError((prev) => ({ ...prev, [item.id]: msg }));
      showToast(msg, true);
    } finally {
      setGitBusyId((cur) => (cur === item.id ? null : cur));
    }
  };

  const handleMergeRequest = async (item: AdminChangeRequest) => {
    const shortSha = item.commit_sha ? item.commit_sha.slice(0, 8) : "";
    const ok = window.confirm(
      `Cherry-pick "${item.title || `Wish #${item.id}`}" (${shortSha}) into main?`,
    );
    if (!ok) return;
    setGitBusyId(item.id);
    setGitActionError((prev) => ({ ...prev, [item.id]: "" }));
    try {
      const res = await apiClient.admin.mergeChangeRequest(item.id);
      setChangeRequests((prev) =>
        prev ? prev.map((r) => (r.id === item.id ? res.request : r)) : prev,
      );
      showToast(res.message || "Merged into main.");
    } catch (err) {
      const msg = errorMessage(err);
      setGitActionError((prev) => ({ ...prev, [item.id]: msg }));
      showToast(msg, true);
    } finally {
      setGitBusyId((cur) => (cur === item.id ? null : cur));
    }
  };

  const refreshDashboard = useCallback(async () => {
    try {
      const [settings, sourceList] = await Promise.all([
        apiClient.admin.getSettings(),
        apiClient.sources.list(),
      ]);
      setSettingsSnapshot(settings);
      setForm(settingsToForm(settings));
      setSources(sourceList);
    } catch (err) {
      setAdminBanner({ msg: errorMessage(err), error: true });
    }
    void refreshZlibStatus();
    void refreshLibgenStatus();
    void loadUsers();
    void loadPairedDevices();
    void loadChangeRequests();
    void refreshT3Status();
  }, [
    loadChangeRequests,
    loadPairedDevices,
    loadUsers,
    refreshLibgenStatus,
    refreshT3Status,
    refreshZlibStatus,
  ]);

  const authenticated = adminStatus?.authenticated === true;
  const setupMode = adminStatus !== null && !adminStatus.password_configured;
  const loginMode = adminStatus !== null && adminStatus.password_configured;
  const passwordFromEnv = adminStatus?.password_source === "env";

  useEffect(() => {
    void refreshAuthStatus();
  }, [refreshAuthStatus]);

  useEffect(() => {
    if (authenticated) void refreshDashboard();
  }, [authenticated, refreshDashboard]);

  /* --------------------------- Handlers --------------------------- */

  const handleLogin = async (event: Event) => {
    event.preventDefault();
    try {
      await apiClient.admin.login(loginPassword);
      setLoginPassword("");
      setAuthBanner(null);
      await refreshAuthStatus();
    } catch (err) {
      setAuthBanner({ msg: errorMessage(err), error: true });
    }
  };

  const handleSetup = async (event: Event) => {
    event.preventDefault();
    if (setupPassword !== setupConfirm) {
      setAuthBanner({ msg: "Passwords do not match.", error: true });
      return;
    }
    try {
      await apiClient.admin.setup(setupPassword);
      setSetupPassword("");
      setSetupConfirm("");
      setAuthBanner(null);
      showToast("Admin password created!");
      await refreshAuthStatus();
    } catch (err) {
      setAuthBanner({ msg: errorMessage(err), error: true });
    }
  };

  const handleLogout = async () => {
    try {
      await apiClient.admin.logout();
    } catch {
      // ignore
    }
    await refreshAuthStatus();
  };

  const updateForm = <K extends keyof SettingsFormState>(
    key: K,
    value: SettingsFormState[K],
  ) => {
    setForm((prev) => ({ ...prev, [key]: value }));
  };

  const handleSaveSettings = async (event: Event) => {
    event.preventDefault();
    const payload: SettingsUpdate = {
      llm_provider: form.llm_provider,
      openai_api_key: form.openai_api_key,
      openai_base_url: form.openai_base_url.trim(),
      openai_model: form.openai_model.trim(),
      anthropic_api_key: form.anthropic_api_key,
      anthropic_model: form.anthropic_model.trim(),
      gemini_api_key: form.gemini_api_key,
      gemini_model: form.gemini_model.trim(),
      ollama_base_url: form.ollama_base_url.trim(),
      ollama_model: form.ollama_model.trim(),
      hardcover_api_key: form.hardcover_api_key,
      opds_url: form.opds_url.trim(),
      opds_username: form.opds_username.trim(),
      opds_password: form.opds_password,
      zlib_cli_enabled: form.zlib_cli_enabled,
      zlib_cli_path: form.zlib_cli_path.trim(),
      zlib_cli_language: form.zlib_cli_language.trim(),
      libgen_enabled: form.libgen_enabled,
      libgen_mirrors: form.libgen_mirrors.trim(),
      libgen_language: form.libgen_language.trim(),
      epub_formatting_check: form.epub_formatting_check,
      kindle_email: form.kindle_email.trim(),
      nightmail_api_key: form.nightmail_api_key,
      nightmail_base_url: form.nightmail_base_url.trim(),
      nightmail_from_email: form.nightmail_from_email.trim(),
      smtp_host: form.smtp_host.trim(),
      smtp_port: parseInt(form.smtp_port, 10) || 587,
      smtp_username: form.smtp_username.trim(),
      smtp_password: form.smtp_password,
      smtp_from_email: form.smtp_from_email.trim(),
      t3_bridge_url: form.t3_bridge_url.trim(),
      t3_bridge_token: form.t3_bridge_token,
      t3_provider: form.t3_provider.trim(),
      t3_model: form.t3_model.trim(),
    };
    try {
      await apiClient.admin.updateSettings(payload);
      setForm((prev) => ({
        ...prev,
        openai_api_key: "",
        anthropic_api_key: "",
        gemini_api_key: "",
        hardcover_api_key: "",
        opds_password: "",
        nightmail_api_key: "",
        smtp_password: "",
        t3_bridge_token: "",
      }));
      setAdminBanner({ msg: "Admin settings saved!", error: false });
      await refreshDashboard();
    } catch (err) {
      setAdminBanner({ msg: errorMessage(err), error: true });
    }
  };

  const handleTestHardcover = async () => {
    setTestingHardcover(true);
    try {
      const result: HardcoverStatus = await apiClient.hardcover.status();
      setHardcoverStatusText(
        result.ok
          ? `✓ Connected as @${result.username || result.name} (${result.books_count} books)`
          : `✗ ${result.error || "Not connected"}`,
      );
    } catch (err) {
      setHardcoverStatusText(`✗ ${errorMessage(err)}`);
    } finally {
      setTestingHardcover(false);
    }
  };

  const handleTestT3Bridge = async () => {
    setTestingT3(true);
    try {
      await refreshT3Status();
    } finally {
      setTestingT3(false);
    }
  };

  const generatePairCodeForUser = async (userId: number | null, label = "") => {
    if (!userId) {
      showToast("Choose a reader for this pairing code first.", true);
      return;
    }
    setPairUserId(userId);
    setGeneratingPair(true);
    try {
      const created = await apiClient.auth.createPairCode({
        label: label.trim(),
        user_id: userId,
      });
      setGeneratedPair(created);
      setPairLabel("");
      showToast("Pairing code generated!");
      requestAnimationFrame(() => {
        const box = document.getElementById("generated-pair-box");
        box?.scrollIntoView({ behavior: "smooth", block: "center" });
      });
      await loadPairedDevices();
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setGeneratingPair(false);
    }
  };

  const handleGeneratePairCode = async () => {
    await generatePairCodeForUser(pairUserId, pairLabel);
  };

  const handleCreateReader = async (event: Event) => {
    event.preventDefault();
    const name = newReaderName.trim();
    if (!name || creatingReader) return;
    setCreatingReader(true);
    try {
      const parsedLimit = Math.max(0, Math.min(100, Number.parseInt(newReaderDailyLimit, 10) || 0));
      const created = await apiClient.admin.createUser({
        display_name: name,
        gift_note: newReaderNote.trim(),
        gift_note_from: newReaderFrom.trim(),
        change_requests_require_approval: newReaderNeedsApproval,
        daily_auto_fetch_limit: parsedLimit,
      });
      setNewReaderName("");
      setNewReaderNote("");
      setNewReaderFrom("");
      setNewReaderNeedsApproval(true);
      setNewReaderDailyLimit("3");
      setAddReaderOpen(false);
      setCreatedReader(created);
      await loadUsers();
      showToast(`Reader "${created.display_name}" added!`);
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setCreatingReader(false);
    }
  };

  const handleToggleApproval = async (user: AdminUser) => {
    setReaderBusyId(user.id);
    try {
      const updated = await apiClient.admin.updateUser(user.id, {
        change_requests_require_approval: !user.change_requests_require_approval,
      });
      setUsers((prev) =>
        prev ? prev.map((row) => (row.id === updated.id ? updated : row)) : prev,
      );
      setCreatedReader((prev) =>
        prev && prev.id === updated.id ? updated : prev,
      );
      showToast(
        updated.change_requests_require_approval
          ? `${updated.display_name} now needs approval for wishes.`
          : `${updated.display_name} can send wishes directly.`,
      );
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setReaderBusyId((current) => (current === user.id ? null : current));
    }
  };

  const startEditReader = (user: AdminUser) => {
    setEditingUserId(user.id);
    setEditDisplayName(user.display_name);
    setEditGiftNote(user.gift_note || "");
    setEditGiftNoteFrom(user.gift_note_from || "");
    setEditDailyLimit(String(user.daily_auto_fetch_limit ?? (user.is_primary ? 0 : 3)));
  };

  const handleSaveReader = async (event: Event, user: AdminUser) => {
    event.preventDefault();
    const name = editDisplayName.trim();
    if (!name) {
      showToast("Reader name cannot be empty.", true);
      return;
    }
    setReaderBusyId(user.id);
    try {
      const parsedLimit = Math.max(0, Math.min(100, Number.parseInt(editDailyLimit, 10) || 0));
      const updated = await apiClient.admin.updateUser(user.id, {
        display_name: name,
        gift_note: editGiftNote.trim(),
        gift_note_from: editGiftNoteFrom.trim(),
        daily_auto_fetch_limit: parsedLimit,
      });
      setUsers((prev) =>
        prev ? prev.map((row) => (row.id === updated.id ? updated : row)) : prev,
      );
      setCreatedReader((prev) =>
        prev && prev.id === updated.id ? updated : prev,
      );
      setEditingUserId(null);
      showToast(`${updated.display_name} updated.`);
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setReaderBusyId((current) => (current === user.id ? null : current));
    }
  };

  const handleDeleteReader = async (user: AdminUser) => {
    const ok = window.confirm(
      `Remove ${user.display_name}? Their library database will be archived on disk and their paired devices will be revoked.`,
    );
    if (!ok) return;
    setReaderBusyId(user.id);
    try {
      await apiClient.admin.deleteUser(user.id);
      setCreatedReader((prev) => (prev && prev.id === user.id ? null : prev));
      if (editingUserId === user.id) setEditingUserId(null);
      showToast(`Removed ${user.display_name}.`);
      await Promise.all([loadUsers(), loadPairedDevices()]);
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setReaderBusyId((current) => (current === user.id ? null : current));
    }
  };

  const handleApproveRequest = async (item: AdminChangeRequest) => {
    if (approvalBusy) return;
    setApprovalBusy({ id: item.id, action: "approve" });
    setGitActionError((prev) => ({ ...prev, [item.id]: "" }));
    try {
      const updated = await apiClient.admin.approveChangeRequest(item.id);
      setChangeRequests((prev) =>
        prev ? prev.map((row) => (row.id === item.id ? updated : row)) : prev,
      );
      showToast("Wish approved and sent to T3 Code!");
      void loadUsers();
    } catch (err) {
      const msg = errorMessage(err);
      setGitActionError((prev) => ({ ...prev, [item.id]: msg }));
      showToast(msg, true);
    } finally {
      setApprovalBusy((current) => (current?.id === item.id ? null : current));
    }
  };

  const handleDeclineRequest = async (item: AdminChangeRequest) => {
    if (approvalBusy) return;
    const reason = (declineReasons[item.id] ?? "").trim();
    setApprovalBusy({ id: item.id, action: "decline" });
    setGitActionError((prev) => ({ ...prev, [item.id]: "" }));
    try {
      const updated = await apiClient.admin.declineChangeRequest(item.id, reason);
      setChangeRequests((prev) =>
        prev ? prev.map((row) => (row.id === item.id ? updated : row)) : prev,
      );
      setDeclineReasons((prev) => ({ ...prev, [item.id]: "" }));
      showToast("Wish declined.");
      void loadUsers();
    } catch (err) {
      const msg = errorMessage(err);
      setGitActionError((prev) => ({ ...prev, [item.id]: msg }));
      showToast(msg, true);
    } finally {
      setApprovalBusy((current) => (current?.id === item.id ? null : current));
    }
  };

  const handleCopyPairLink = async () => {
    if (!generatedPair?.pair_url) return;
    try {
      await navigator.clipboard.writeText(generatedPair.pair_url);
      showToast("Pairing link copied!");
    } catch {
      showToast("Could not copy automatically — select the link below.", true);
    }
  };

  const handleCopyPairCode = async () => {
    if (!generatedPair?.code) return;
    try {
      await navigator.clipboard.writeText(generatedPair.code);
      showToast("Pairing code copied!");
    } catch {
      showToast("Could not copy automatically — select the code above.", true);
    }
  };

  const handleRevokeDevice = async (deviceId: number) => {
    try {
      await apiClient.auth.deleteDevice(deviceId);
      showToast("Device revoked.");
      await loadPairedDevices();
    } catch (err) {
      showToast(errorMessage(err), true);
    }
  };

  const handleChangePassword = async (event: Event) => {
    event.preventDefault();
    try {
      await apiClient.admin.changePassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
      showToast("Admin password updated!");
    } catch (err) {
      showToast(errorMessage(err), true);
    }
  };

  /* --------------------------- Render --------------------------- */

  return (
    <Fragment>
      <header class="topbar">
        <div class="topbar-inner">
          <div class="brand">
            <div class="brand-mark" aria-hidden="true">
              <img src="/static/logo-mark.png?v=2" alt="" width={36} height={36} />
            </div>
            <div>
              <h1>FOIR Admin</h1>
              <p class="tagline">System &amp; Integration Settings</p>
            </div>
          </div>

          <div class="header-controls">
            <a href="/" class="btn btn-secondary btn-sm">
              ← Back to FOIR
            </a>
            <button
              type="button"
              class={`btn btn-ghost btn-sm${authenticated ? "" : " hidden"}`}
              id="admin-logout-btn"
              onClick={() => void handleLogout()}
            >
              Sign Out
            </button>
            <button
              type="button"
              class="theme-toggle"
              id="theme-toggle-btn"
              title="Toggle Paper / Night mode"
              aria-label="Toggle dark mode"
              onClick={toggleTheme}
            >
              <span id="theme-toggle-icon">{theme === "dark" ? "☀" : "☾"}</span>
              <span id="theme-toggle-label">{theme === "dark" ? "Paper" : "Night"}</span>
            </button>
          </div>
        </div>
      </header>

      <main class="container" style={{ paddingTop: "2rem", paddingBottom: "3rem" }}>
        {/* ==================== AUTH GATE (SETUP / LOGIN) ==================== */}
        <section
          id="admin-auth-section"
          class={adminStatus !== null && !authenticated ? undefined : "hidden"}
          style={{ maxWidth: "440px", margin: "2rem auto" }}
        >
          <div class="card stack">
            <div class="eyebrow" id="admin-auth-eyebrow">
              {setupMode ? "First-Time Setup" : "Admin Access"}
            </div>
            <h2 id="admin-auth-heading">
              {setupMode ? "Create Admin Password" : "Sign in to FOIR Admin"}
            </h2>
            <p class="muted small" id="admin-auth-desc">
              {setupMode
                ? "Set a password for /admin so technical settings stay hidden from the main FOIR app. You can also override it anytime via ADMIN_PASSWORD in .env."
                : "Enter your admin password to manage API keys, book sources, SMTP, T3 Code, and paired devices."}
            </p>

            <div
              id="admin-auth-banner"
              class={
                authBanner
                  ? `banner ${authBanner.error ? "banner-error" : "banner-success"}`
                  : "banner hidden"
              }
            >
              {authBanner?.msg}
            </div>

            <form
              id="admin-login-form"
              class={loginMode ? "stack" : "stack hidden"}
              onSubmit={handleLogin}
            >
              <div class="field-group">
                <label class="field-label" for="admin-login-password">
                  Admin Password
                </label>
                <input
                  type="password"
                  id="admin-login-password"
                  autocomplete="current-password"
                  required
                  value={loginPassword}
                  onInput={(event) => setLoginPassword(event.currentTarget.value)}
                />
              </div>
              <button type="submit" class="btn btn-primary btn-lg" id="admin-login-btn">
                Sign In
              </button>
            </form>

            <form
              id="admin-setup-form"
              class={setupMode ? "stack" : "stack hidden"}
              onSubmit={handleSetup}
            >
              <div class="field-group">
                <label class="field-label" for="admin-setup-password">
                  Choose Admin Password (min 6 characters)
                </label>
                <input
                  type="password"
                  id="admin-setup-password"
                  minlength={6}
                  autocomplete="new-password"
                  required
                  value={setupPassword}
                  onInput={(event) => setSetupPassword(event.currentTarget.value)}
                />
              </div>
              <div class="field-group">
                <label class="field-label" for="admin-setup-confirm">
                  Confirm Password
                </label>
                <input
                  type="password"
                  id="admin-setup-confirm"
                  minlength={6}
                  autocomplete="new-password"
                  required
                  value={setupConfirm}
                  onInput={(event) => setSetupConfirm(event.currentTarget.value)}
                />
              </div>
              <button type="submit" class="btn btn-primary btn-lg" id="admin-setup-btn">
                Set Admin Password
              </button>
            </form>
          </div>
        </section>

        {/* ==================== ADMIN DASHBOARD ==================== */}
        <section id="admin-dashboard" class={authenticated ? undefined : "hidden"}>
          <div class="panel-header">
            <div>
              <div class="eyebrow">Back Office · Configuration</div>
              <h2>Admin Settings</h2>
              <p class="muted">
                Technical settings hidden from the reader view: LLM keys, book sources,
                SMTP, T3 Code bridge, and paired devices.
              </p>
            </div>
            <div class="header-actions">
              <a
                href="/api/admin/export-training-data"
                class="btn btn-secondary"
                download="foir-training-data.jsonl"
              >
                ↓ Export Training Data (.jsonl)
              </a>
            </div>
          </div>

          <div
            id="admin-banner"
            class={
              adminBanner
                ? `banner ${adminBanner.error ? "banner-error" : "banner-success"}`
                : "banner hidden"
            }
          >
            {adminBanner?.msg}
          </div>

          {authenticated ? (
            <LibraryHealthPanel users={users} onToast={showToast} />
          ) : null}

          <div class="card" style={{ marginBottom: "1.5rem" }}>
            <h3>Active Book Sources</h3>
            <p class="muted small">
              FOIR checks every configured book source when displaying recommendations.
            </p>
            <div id="sources-status-list" class="sources-grid">
              {sources.map((src) => (
                <div class="source-tile" key={src.source_id}>
                  <div class="row-between">
                    <strong>{src.display_name}</strong>
                    <span class={`source-status ${src.configured ? "on" : "off"}`}>
                      {src.configured ? "Active" : "Not configured"}
                    </span>
                  </div>
                  <p class="small muted" style={{ marginTop: "0.35rem" }}>
                    {src.description}
                  </p>
                </div>
              ))}
            </div>
          </div>

          <form id="admin-settings-form" class="settings-grid" onSubmit={handleSaveSettings}>
            <div class="card stack">
              <h3>Recommendation Engine (LLM)</h3>
              <div class="field-group">
                <label class="field-label">Provider</label>
                <select
                  id="set-llm-provider"
                  value={form.llm_provider}
                  onChange={(event) => updateForm("llm_provider", event.currentTarget.value)}
                >
                  <option value="auto">Auto (use first configured key)</option>
                  <option value="openai">OpenAI / OpenAI-Compatible</option>
                  <option value="anthropic">Anthropic (Claude)</option>
                  <option value="gemini">Google Gemini</option>
                  <option value="ollama">Local Ollama</option>
                  <option value="opencode">OpenCode CLI (opencode run)</option>
                  <option value="none">Free Catalog Only (Open Library + Google Books)</option>
                </select>
              </div>
              <div class="field-group">
                <label class="field-label">
                  OpenAI API Key{" "}
                  <span class="secret-badge" id="badge-openai_api_key">
                    {settingsSnapshot?.openai_api_key_set ? "✓ configured" : ""}
                  </span>
                </label>
                <input
                  type="password"
                  id="set-openai-key"
                  placeholder="sk-... (leave blank to keep existing)"
                  value={form.openai_api_key}
                  onInput={(event) => updateForm("openai_api_key", event.currentTarget.value)}
                />
              </div>
              <div class="two-col">
                <div class="field-group">
                  <label class="field-label">OpenAI Base URL</label>
                  <input
                    type="text"
                    id="set-openai-url"
                    placeholder="https://api.openai.com/v1"
                    value={form.openai_base_url}
                    onInput={(event) => updateForm("openai_base_url", event.currentTarget.value)}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label">OpenAI Model</label>
                  <input
                    type="text"
                    id="set-openai-model"
                    placeholder="gpt-4o-mini"
                    value={form.openai_model}
                    onInput={(event) => updateForm("openai_model", event.currentTarget.value)}
                  />
                </div>
              </div>
              <div class="two-col">
                <div class="field-group">
                  <label class="field-label">
                    Anthropic Key{" "}
                    <span class="secret-badge" id="badge-anthropic_api_key">
                      {settingsSnapshot?.anthropic_api_key_set ? "✓ configured" : ""}
                    </span>
                  </label>
                  <input
                    type="password"
                    id="set-anthropic-key"
                    placeholder="sk-ant-..."
                    value={form.anthropic_api_key}
                    onInput={(event) => updateForm("anthropic_api_key", event.currentTarget.value)}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label">Anthropic Model</label>
                  <input
                    type="text"
                    id="set-anthropic-model"
                    placeholder="claude-3-5-sonnet-latest"
                    value={form.anthropic_model}
                    onInput={(event) => updateForm("anthropic_model", event.currentTarget.value)}
                  />
                </div>
              </div>
              <div class="two-col">
                <div class="field-group">
                  <label class="field-label">
                    Gemini API Key{" "}
                    <span class="secret-badge" id="badge-gemini_api_key">
                      {settingsSnapshot?.gemini_api_key_set ? "✓ configured" : ""}
                    </span>
                  </label>
                  <input
                    type="password"
                    id="set-gemini-key"
                    placeholder="AIza..."
                    value={form.gemini_api_key}
                    onInput={(event) => updateForm("gemini_api_key", event.currentTarget.value)}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label">Gemini Model</label>
                  <input
                    type="text"
                    id="set-gemini-model"
                    placeholder="gemini-flash-latest"
                    value={form.gemini_model}
                    onInput={(event) => updateForm("gemini_model", event.currentTarget.value)}
                  />
                </div>
              </div>
              <div class="two-col">
                <div class="field-group">
                  <label class="field-label">Ollama URL</label>
                  <input
                    type="text"
                    id="set-ollama-url"
                    placeholder="http://host.docker.internal:11434"
                    value={form.ollama_base_url}
                    onInput={(event) => updateForm("ollama_base_url", event.currentTarget.value)}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label">Ollama Model</label>
                  <input
                    type="text"
                    id="set-ollama-model"
                    placeholder="llama3.1"
                    value={form.ollama_model}
                    onInput={(event) => updateForm("ollama_model", event.currentTarget.value)}
                  />
                </div>
              </div>

              <hr style={{ border: 0, borderTop: "1px solid var(--border)", margin: "0.4rem 0" }} />
              <div class="field-group">
                <label class="field-label">
                  Hardcover.app API Token{" "}
                  <span class="secret-badge" id="badge-hardcover_api_key">
                    {settingsSnapshot?.hardcover_api_key_set ? "✓ configured" : ""}
                  </span>
                </label>
                <input
                  type="password"
                  id="set-hardcover-key"
                  placeholder="Paste your Hardcover Bearer token (leave blank to keep existing)"
                  value={form.hardcover_api_key}
                  onInput={(event) => updateForm("hardcover_api_key", event.currentTarget.value)}
                />
                <div class="field-hint-row">
                  <span class="small muted" id="hardcover-status-text">
                    {hardcoverStatusText ?? (
                      <Fragment>
                        Get a token at{" "}
                        <a
                          href="https://hardcover.app/account/api"
                          target="_blank"
                          rel="noopener"
                        >
                          hardcover.app/account/api
                        </a>
                        .
                      </Fragment>
                    )}
                  </span>
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    id="test-hardcover-btn"
                    disabled={testingHardcover}
                    onClick={() => void handleTestHardcover()}
                  >
                    Test Hardcover
                  </button>
                </div>
              </div>
            </div>

            <div class="stack">
              <div class="card stack">
                <h3>OPDS &amp; Mirror Book Sources</h3>
                <div class="field-group">
                  <label class="field-label">
                    OPDS Catalog URL (Calibre-Web / Kavita / Standard Ebooks)
                  </label>
                  <input
                    type="text"
                    id="set-opds-url"
                    placeholder="http://calibre-web:8083/opds"
                    value={form.opds_url}
                    onInput={(event) => updateForm("opds_url", event.currentTarget.value)}
                  />
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">OPDS Username</label>
                    <input
                      type="text"
                      id="set-opds-user"
                      placeholder="optional"
                      value={form.opds_username}
                      onInput={(event) =>
                        updateForm("opds_username", event.currentTarget.value)
                      }
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">
                      OPDS Password{" "}
                      <span class="secret-badge" id="badge-opds_password">
                        {settingsSnapshot?.opds_password_set ? "✓ configured" : ""}
                      </span>
                    </label>
                    <input
                      type="password"
                      id="set-opds-pass"
                      placeholder="optional"
                      value={form.opds_password}
                      onInput={(event) => updateForm("opds_password", event.currentTarget.value)}
                    />
                  </div>
                </div>
              </div>

              <div class="card stack">
                <h3>Z-Library (zlib CLI)</h3>
                <p class="muted small">
                  Searches and downloads EPUBs through the <code>zlib</code> CLI using the
                  session saved by <code>zlib login</code>.
                </p>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label" for="new-reader-daily-limit">
                      Daily Swipe Auto-Fetches (0 = unlimited)
                    </label>
                    <input
                      type="number"
                      id="new-reader-daily-limit"
                      min={0}
                      max={100}
                      value={newReaderDailyLimit}
                      onInput={(event) => setNewReaderDailyLimit(event.currentTarget.value)}
                    />
                  </div>
                </div>
                <label class="checkbox-pill">
                  <input
                    type="checkbox"
                    id="set-zlib-cli-enabled"
                    checked={form.zlib_cli_enabled}
                    onChange={(event) =>
                      updateForm("zlib_cli_enabled", event.currentTarget.checked)
                    }
                  />
                  <span>Use Z-Library as a book source</span>
                </label>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">Binary Path</label>
                    <input
                      type="text"
                      id="set-zlib-cli-path"
                      placeholder="zlib (found on PATH)"
                      value={form.zlib_cli_path}
                      onInput={(event) => updateForm("zlib_cli_path", event.currentTarget.value)}
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">Language Filter</label>
                    <input
                      type="text"
                      id="set-zlib-cli-language"
                      placeholder="english (default; 'any' for all)"
                      value={form.zlib_cli_language}
                      onInput={(event) =>
                        updateForm("zlib_cli_language", event.currentTarget.value)
                      }
                    />
                  </div>
                </div>
                <p class="small muted" id="zlib-cli-status">
                  {zlibStatusText}
                </p>
              </div>

              <div class="card stack">
                <h3>LibGen (libgen-downloader)</h3>
                <p class="muted small">
                  Searches LibGen+ mirrors and fails over across LibGen+ and LibGen SPA
                  download mirrors using{" "}
                  <code>obsfx/libgen-downloader</code>'s remote mirror list (no login
                  required).
                </p>
                <label class="checkbox-pill">
                  <input
                    type="checkbox"
                    id="set-libgen-enabled"
                    checked={form.libgen_enabled}
                    onChange={(event) =>
                      updateForm("libgen_enabled", event.currentTarget.checked)
                    }
                  />
                  <span>Use LibGen as a book source</span>
                </label>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">Custom Mirrors (optional)</label>
                    <input
                      type="text"
                      id="set-libgen-mirrors"
                      placeholder="https://libgen.li, https://libgen.vg (blank = auto)"
                      value={form.libgen_mirrors}
                      onInput={(event) =>
                        updateForm("libgen_mirrors", event.currentTarget.value)
                      }
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">Language Filter</label>
                    <input
                      type="text"
                      id="set-libgen-language"
                      placeholder="english (default; 'any' for all)"
                      value={form.libgen_language}
                      onInput={(event) =>
                        updateForm("libgen_language", event.currentTarget.value)
                      }
                    />
                  </div>
                </div>
                <p class="small muted" id="libgen-status">
                  {libgenStatusText}
                </p>
              </div>

              <div class="card stack">
                <h3>EPUB Formatting Validation</h3>
                <p class="muted small">
                  Inspects downloaded EPUB prose for mid-sentence paragraph breaks, PDF line-wrap
                  artifacts, stray page numbers, garbled encoding, and image-only scans.
                </p>
                <div class="field-group">
                  <label class="field-label" for="set-epub-formatting-check">
                    Validation Mode
                  </label>
                  <select
                    id="set-epub-formatting-check"
                    value={form.epub_formatting_check}
                    onChange={(event) =>
                      updateForm("epub_formatting_check", event.currentTarget.value)
                    }
                  >
                    <option value="prefer_clean">
                      Prefer clean copies (skip messy PDF rips, fall back with warning if none found)
                    </option>
                    <option value="strict">
                      Strict (reject poorly formatted EPUBs outright)
                    </option>
                    <option value="off">
                      Off (skip formatting check during downloads)
                    </option>
                  </select>
                </div>
              </div>

              <div class="card stack">
                <h3>Send-to-Kindle (Nightmail / SMTP)</h3>
                <p class="muted small">
                  Approve the sender email inside Amazon Personal Document Settings. Nightmail is
                  used automatically when an API key is configured; otherwise SMTP is used.
                </p>
                <div class="field-group">
                  <label class="field-label">Default Kindle Email</label>
                  <input
                    type="email"
                    id="set-kindle-email"
                    placeholder="yourname_123@kindle.com"
                    value={form.kindle_email}
                    onInput={(event) => updateForm("kindle_email", event.currentTarget.value)}
                  />
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">
                      Nightmail API Key{" "}
                      <span class="secret-badge" id="badge-nightmail_api_key">
                        {settingsSnapshot?.nightmail_api_key_set ? "✓ configured" : ""}
                      </span>
                    </label>
                    <input
                      type="password"
                      id="set-nightmail-key"
                      placeholder="nm_..."
                      value={form.nightmail_api_key}
                      onInput={(event) =>
                        updateForm("nightmail_api_key", event.currentTarget.value)
                      }
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">Nightmail From Email</label>
                    <input
                      type="email"
                      id="set-nightmail-from"
                      placeholder="books@foir.maybalco.com"
                      value={form.nightmail_from_email}
                      onInput={(event) =>
                        updateForm("nightmail_from_email", event.currentTarget.value)
                      }
                    />
                  </div>
                </div>
                <div class="field-group">
                  <label class="field-label">Nightmail Base URL</label>
                  <input
                    type="url"
                    id="set-nightmail-url"
                    placeholder="https://nightmail.dev"
                    value={form.nightmail_base_url}
                    onInput={(event) =>
                      updateForm("nightmail_base_url", event.currentTarget.value)
                    }
                  />
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">SMTP Host</label>
                    <input
                      type="text"
                      id="set-smtp-host"
                      placeholder="smtp.gmail.com"
                      value={form.smtp_host}
                      onInput={(event) => updateForm("smtp_host", event.currentTarget.value)}
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">SMTP Port</label>
                    <input
                      type="number"
                      id="set-smtp-port"
                      placeholder="587"
                      value={form.smtp_port}
                      onInput={(event) => updateForm("smtp_port", event.currentTarget.value)}
                    />
                  </div>
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">SMTP Username</label>
                    <input
                      type="text"
                      id="set-smtp-user"
                      placeholder="you@gmail.com"
                      value={form.smtp_username}
                      onInput={(event) => updateForm("smtp_username", event.currentTarget.value)}
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">
                      SMTP Password / App Password{" "}
                      <span class="secret-badge" id="badge-smtp_password">
                        {settingsSnapshot?.smtp_password_set ? "✓ configured" : ""}
                      </span>
                    </label>
                    <input
                      type="password"
                      id="set-smtp-pass"
                      placeholder="app password"
                      value={form.smtp_password}
                      onInput={(event) => updateForm("smtp_password", event.currentTarget.value)}
                    />
                  </div>
                </div>
                <div class="field-group">
                  <label class="field-label">From Email</label>
                  <input
                    type="email"
                    id="set-smtp-from"
                    placeholder="you@gmail.com"
                    value={form.smtp_from_email}
                    onInput={(event) => updateForm("smtp_from_email", event.currentTarget.value)}
                  />
                </div>
              </div>

              <div class="card stack">
                <h3>T3 Code Change Requests</h3>
                <p class="muted small">
                  Connects the in-app <strong>✎ Request</strong> button to the host-side{" "}
                  <code>scripts/t3_bridge.py</code> service.
                </p>
                <div class="field-group">
                  <label class="field-label">T3 Bridge URL</label>
                  <input
                    type="text"
                    id="set-t3-bridge-url"
                    placeholder="http://host.docker.internal:3774"
                    value={form.t3_bridge_url}
                    onInput={(event) => updateForm("t3_bridge_url", event.currentTarget.value)}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label">
                    T3 Bridge Token{" "}
                    <span class="secret-badge" id="badge-t3_bridge_token">
                      {settingsSnapshot?.t3_bridge_token_set ? "✓ configured" : ""}
                    </span>
                  </label>
                  <input
                    type="password"
                    id="set-t3-bridge-token"
                    placeholder="Shared bearer token (leave blank to keep existing)"
                    value={form.t3_bridge_token}
                    onInput={(event) => updateForm("t3_bridge_token", event.currentTarget.value)}
                  />
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label">Provider Override (optional)</label>
                    <input
                      type="text"
                      id="set-t3-provider"
                      placeholder="Leave blank for T3 default"
                      value={form.t3_provider}
                      onInput={(event) => updateForm("t3_provider", event.currentTarget.value)}
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label">Model Override (optional)</label>
                    <input
                      type="text"
                      id="set-t3-model"
                      placeholder="Leave blank for T3 default"
                      value={form.t3_model}
                      onInput={(event) => updateForm("t3_model", event.currentTarget.value)}
                    />
                  </div>
                </div>
                <div class="field-hint-row">
                  <span class="small muted" id="t3-bridge-status-text">
                    {t3StatusText}
                  </span>
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    id="test-t3-bridge-btn"
                    disabled={testingT3}
                    onClick={() => void handleTestT3Bridge()}
                  >
                    Test T3 Code
                  </button>
                </div>
              </div>
            </div>

            <div class="full-span">
              <button type="submit" class="btn btn-primary btn-lg">
                Save Admin Settings
              </button>
            </div>
          </form>

          <div class="card stack" style={{ marginTop: "1.5rem" }}>
            <div class="row-between">
              <div>
                <h3>In-App Change Requests</h3>
                <p class="muted small">
                  Review what was requested, the plain-English summary shown in FOIR, technical
                  details, diffs on the <code>wishes</code> branch, and 1-click Revert or Merge to{" "}
                  <code>main</code>.
                </p>
              </div>
              <div class="admin-req-header-actions">
                {(changeRequests ?? []).filter(
                  (item) => item.status === "pending_approval",
                ).length > 0 ? (
                  <span class="pending-approval-pill" id="pending-approval-count">
                    {
                      (changeRequests ?? []).filter(
                        (item) => item.status === "pending_approval",
                      ).length
                    }{" "}
                    awaiting approval
                  </span>
                ) : null}
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  id="admin-refresh-requests-btn"
                  onClick={() => void loadChangeRequests()}
                >
                  Refresh
                </button>
              </div>
            </div>
            <div id="admin-change-requests-list" class="change-requests-list">
              {changeRequests === null && !changeRequestsError ? (
                <p class="small muted">No change requests yet.</p>
              ) : changeRequestsError ? (
                <p class="small muted">Could not load requests: {changeRequestsError}</p>
              ) : changeRequests !== null && changeRequests.length === 0 ? (
                <p class="small muted">No change requests yet.</p>
              ) : (
                (changeRequests ?? []).map((item) => {
                  const when = item.created_at
                    ? new Date(item.created_at).toLocaleString()
                    : "";
                  const readerSummary = item.reader_summary || item.last_reply;
                  const techDetails = item.technical_details || "";
                  const shortSha = item.commit_sha ? item.commit_sha.slice(0, 8) : "";
                  const loadedDiff = requestDiffs[item.id];
                  const diffLoading = diffLoadingId === item.id;
                  const diffErr = diffErrors[item.id];
                  const actionErr = gitActionError[item.id];
                  const busy = gitBusyId === item.id;
                  const approvalActionBusy =
                    approvalBusy?.id === item.id ? approvalBusy.action : null;
                  const isReverted = item.git_state === "reverted";
                  const isMerged = item.git_state === "merged";

                  return (
                    <div class="change-req-item" key={item.id}>
                      <div class="change-req-header">
                        <div>
                          <div class="change-req-title">
                            #{item.id} · {item.title || "Change request"}
                          </div>
                          <div class="change-req-meta">
                            {item.user_name || item.requested_by ? (
                              <span class="reader-badge">
                                {item.user_name || item.requested_by}
                              </span>
                            ) : null}
                            {when}
                            {item.page_context ? ` · ${item.page_context}` : ""}
                          </div>
                        </div>
                        <div class="admin-req-badges">
                          {item.git_branch || shortSha ? (
                            <span
                              class={`admin-req-git-badge${
                                isReverted
                                  ? " reverted"
                                  : isMerged
                                    ? " merged"
                                    : shortSha
                                      ? " live"
                                      : ""
                              }`}
                            >
                              {isReverted
                                ? `Reverted${item.reverted_commit_sha ? ` (${item.reverted_commit_sha.slice(0, 7)})` : ""}`
                                : isMerged
                                  ? `Merged to main (${shortSha})`
                                  : `${item.git_branch || "wishes"}${shortSha ? ` @ ${shortSha}` : ""}`}
                            </span>
                          ) : null}
                          <span
                            class={`change-req-status${
                              item.status === "pending_approval"
                                ? " waiting"
                                : item.status === "declined"
                                  ? " failed"
                                  : ""
                            }`}
                          >
                            {item.status === "pending_approval"
                              ? "Waiting for approval"
                              : item.status === "declined"
                                ? "Not this time"
                                : item.status || "starting"}
                          </span>
                        </div>
                      </div>

                      <div>
                        <div class="admin-req-section-label">Requested</div>
                        <div class="change-req-desc">{item.description}</div>
                      </div>

                      {readerSummary ? (
                        <div>
                          <div class="admin-req-section-label">Shown to reader</div>
                          <div class="change-req-reply">{readerSummary}</div>
                        </div>
                      ) : null}

                      {item.files_changed && item.files_changed.length > 0 ? (
                        <div>
                          <div class="admin-req-section-label">
                            Files changed ({item.files_changed.length})
                          </div>
                          <div class="admin-req-files">
                            {item.files_changed.map((file) => (
                              <span class="admin-req-file-chip" key={file}>
                                {file}
                              </span>
                            ))}
                          </div>
                        </div>
                      ) : null}

                      {techDetails && techDetails !== readerSummary ? (
                        <details class="admin-req-details">
                          <summary>Technical details &amp; agent notes</summary>
                          <div class="admin-req-tech-body">{techDetails}</div>
                        </details>
                      ) : null}

                      {loadedDiff ? (
                        <div>
                          <div class="admin-req-section-label">
                            Commit diff ({loadedDiff.commit_sha.slice(0, 8)}
                            {loadedDiff.in_main ? " · in main" : ""})
                          </div>
                          {loadedDiff.diff_stat ? (
                            <pre class="admin-req-diff-pre">{loadedDiff.diff_stat}</pre>
                          ) : null}
                          <pre class="admin-req-diff-pre">
                            {loadedDiff.diff || "(empty diff)"}
                          </pre>
                        </div>
                      ) : null}

                      {diffErr ? (
                        <p class="small" style={{ color: "#9e3b2e", margin: 0 }}>
                          {diffErr}
                        </p>
                      ) : null}

                      {actionErr ? (
                        <p class="small" style={{ color: "#9e3b2e", margin: 0 }}>
                          {actionErr}
                        </p>
                      ) : null}

                      {item.error ? (
                        <p class="small" style={{ color: "#9e3b2e", margin: 0 }}>
                          {item.error}
                        </p>
                      ) : null}

                      {item.status === "pending_approval" ? (
                        <div class="admin-req-approval-row">
                          <input
                            type="text"
                            placeholder="Optional note shown to reader..."
                            maxLength={600}
                            aria-label={`Decline note for wish #${item.id}`}
                            value={declineReasons[item.id] ?? ""}
                            onInput={(event) => {
                              const value = event.currentTarget.value;
                              setDeclineReasons((current) => ({
                                ...current,
                                [item.id]: value,
                              }));
                            }}
                          />
                          <div class="admin-req-approval-actions">
                            <button
                              type="button"
                              class="btn btn-primary btn-sm"
                              disabled={approvalActionBusy !== null}
                              onClick={() => void handleApproveRequest(item)}
                            >
                              {approvalActionBusy === "approve"
                                ? "Approving…"
                                : "Approve & Send to T3"}
                            </button>
                            <button
                              type="button"
                              class="btn btn-secondary btn-sm"
                              disabled={approvalActionBusy !== null}
                              onClick={() => void handleDeclineRequest(item)}
                            >
                              {approvalActionBusy === "decline"
                                ? "Declining…"
                                : "Decline"}
                            </button>
                          </div>
                        </div>
                      ) : null}

                      <div class="admin-req-actions">
                        {item.commit_sha ? (
                          <button
                            type="button"
                            class="btn btn-secondary btn-sm"
                            disabled={diffLoading}
                            onClick={() => void handleToggleDiff(item.id)}
                          >
                            {diffLoading
                              ? "Loading diff…"
                              : loadedDiff
                                ? "Hide Diff"
                                : "View Diff"}
                          </button>
                        ) : null}

                        {item.commit_sha && !isReverted ? (
                          <button
                            type="button"
                            class="btn btn-secondary btn-sm btn-danger-outline"
                            disabled={busy}
                            onClick={() => void handleRevertRequest(item)}
                          >
                            {busy ? "Working…" : "Revert Change"}
                          </button>
                        ) : null}

                        {item.commit_sha && !isReverted && !isMerged ? (
                          <button
                            type="button"
                            class="btn btn-secondary btn-sm"
                            disabled={busy}
                            onClick={() => void handleMergeRequest(item)}
                          >
                            {busy ? "Working…" : "Merge to main"}
                          </button>
                        ) : null}

                        {item.thread_link ? (
                          <a
                            href={item.thread_link}
                            target="_blank"
                            rel="noopener"
                            class="small"
                            style={{ marginLeft: "auto" }}
                          >
                            Open in T3 Code ↗
                          </a>
                        ) : null}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>

          <div class="card stack" id="admin-readers-card" style={{ marginTop: "1.5rem" }}>
            <div class="row-between">
              <div>
                <h3>Readers &amp; Friends</h3>
                <p class="muted small">
                  Each reader gets their own library, shelves, Kindle email, and paired
                  devices.
                </p>
              </div>
              <div class="admin-readers-header-actions">
                <span class="reader-count-pill">
                  {users === null
                    ? "Loading…"
                    : `${users.length} ${users.length === 1 ? "reader" : "readers"}`}
                </span>
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  id="toggle-add-reader-btn"
                  onClick={() => setAddReaderOpen((open) => !open)}
                >
                  {addReaderOpen ? "Cancel" : "+ Add Reader"}
                </button>
              </div>
            </div>

            {addReaderOpen ? (
              <form
                id="add-reader-form"
                class="add-reader-form stack"
                onSubmit={(event) => void handleCreateReader(event)}
              >
                <div class="field-group">
                  <label class="field-label" for="new-reader-name">
                    Reader Name
                  </label>
                  <input
                    type="text"
                    id="new-reader-name"
                    placeholder="e.g. Sarah"
                    maxLength={80}
                    required
                    value={newReaderName}
                    onInput={(event) => setNewReaderName(event.currentTarget.value)}
                  />
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label" for="new-reader-from">
                      Signed From (optional)
                    </label>
                    <input
                      type="text"
                      id="new-reader-from"
                      placeholder="e.g. Love, Sam"
                      maxLength={80}
                      value={newReaderFrom}
                      onInput={(event) => setNewReaderFrom(event.currentTarget.value)}
                    />
                  </div>
                  <div class="field-group">
                    <label class="field-label" for="new-reader-note">
                      Dedication / Welcome Note (optional)
                    </label>
                    <input
                      type="text"
                      id="new-reader-note"
                      placeholder="A little note shown on their home screen..."
                      maxLength={1000}
                      value={newReaderNote}
                      onInput={(event) => setNewReaderNote(event.currentTarget.value)}
                    />
                  </div>
                </div>
                <div class="two-col">
                  <div class="field-group">
                    <label class="field-label" for="new-reader-daily-limit">
                      Daily Swipe Auto-Fetches (0 = unlimited)
                    </label>
                    <input
                      type="number"
                      id="new-reader-daily-limit"
                      min={0}
                      max={100}
                      value={newReaderDailyLimit}
                      onInput={(event) => setNewReaderDailyLimit(event.currentTarget.value)}
                    />
                  </div>
                </div>
                <label class="checkbox-pill">
                  <input
                    type="checkbox"
                    id="new-reader-needs-approval"
                    checked={newReaderNeedsApproval}
                    onChange={(event) =>
                      setNewReaderNeedsApproval(event.currentTarget.checked)
                    }
                  />
                  <span>Require my approval before sending wishes to T3 Code</span>
                </label>
                <div class="row-between">
                  <span class="small muted">
                    They can pair their own device right after creation.
                  </span>
                  <button
                    type="submit"
                    class="btn btn-primary btn-sm"
                    id="create-reader-btn"
                    disabled={creatingReader}
                  >
                    {creatingReader ? "Adding…" : "Create Reader"}
                  </button>
                </div>
              </form>
            ) : null}

            {createdReader ? (
              <div
                class="banner banner-success reader-created-banner"
                id="reader-created-banner"
              >
                <div class="row-between">
                  <span>
                    <strong>{createdReader.display_name}</strong> is ready. Generate a
                    one-time pairing link so they can sign in.
                  </span>
                  <button
                    type="button"
                    class="btn btn-primary btn-sm"
                    disabled={generatingPair}
                    onClick={() => void generatePairCodeForUser(createdReader.id)}
                  >
                    Generate Pair Link
                  </button>
                </div>
              </div>
            ) : null}

            <div id="admin-readers-list" class="readers-list">
              {users === null ? (
                <p class="small muted">Loading readers…</p>
              ) : users.length === 0 ? (
                <p class="small muted">No readers yet.</p>
              ) : (
                users.map((user) => {
                  const busy = readerBusyId === user.id;
                  const isEditing = editingUserId === user.id;
                  return (
                    <div
                      class="source-tile reader-tile"
                      key={user.id}
                      data-user-id={user.id}
                    >
                      {isEditing ? (
                        <form
                          class="stack reader-edit-form"
                          onSubmit={(event) => void handleSaveReader(event, user)}
                        >
                          <div class="two-col">
                            <div class="field-group">
                              <label class="field-label">Reader Name</label>
                              <input
                                type="text"
                                maxLength={80}
                                required
                                value={editDisplayName}
                                onInput={(event) =>
                                  setEditDisplayName(event.currentTarget.value)
                                }
                              />
                            </div>
                            <div class="field-group">
                              <label class="field-label">Signed From</label>
                              <input
                                type="text"
                                maxLength={80}
                                value={editGiftNoteFrom}
                                onInput={(event) =>
                                  setEditGiftNoteFrom(event.currentTarget.value)
                                }
                              />
                            </div>
                          </div>
                          <div class="field-group">
                            <label class="field-label">Welcome Note</label>
                            <textarea
                              rows={2}
                              maxLength={1000}
                              value={editGiftNote}
                              onInput={(event) =>
                                setEditGiftNote(event.currentTarget.value)
                              }
                            />
                          </div>
                          <div class="field-group">
                            <label class="field-label">
                              Daily Swipe Auto-Fetches (0 = unlimited)
                            </label>
                            <input
                              type="number"
                              min={0}
                              max={100}
                              value={editDailyLimit}
                              onInput={(event) =>
                                setEditDailyLimit(event.currentTarget.value)
                              }
                            />
                          </div>
                          <div class="reader-tile-actions">
                            <button
                              type="submit"
                              class="btn btn-primary btn-sm"
                              disabled={busy}
                            >
                              {busy ? "Saving…" : "Save"}
                            </button>
                            <button
                              type="button"
                              class="btn btn-secondary btn-sm"
                              onClick={() => setEditingUserId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      ) : (
                        <Fragment>
                          <div class="row-between reader-tile-head">
                            <div>
                              <div class="reader-tile-name">
                                <strong>{user.display_name}</strong>
                                <span
                                  class={`reader-badge${
                                    user.is_primary ? " primary" : ""
                                  }`}
                                >
                                  {user.is_primary ? "Primary" : "Friend"}
                                </span>
                                <span class="reader-slug">@{user.slug}</span>
                              </div>
                              <p class="small muted reader-meta">
                                {user.book_count}{" "}
                                {user.book_count === 1 ? "book" : "books"} ·{" "}
                                {user.device_count}{" "}
                                {user.device_count === 1 ? "device" : "devices"} · Kindle{" "}
                                {user.kindle_email_set ? "configured" : "not set"} ·{" "}
                                {(user.daily_auto_fetch_limit ?? 0) === 0
                                  ? "Auto-fetch: unlimited"
                                  : `Auto-fetch: ${user.auto_fetches_today ?? 0}/${user.daily_auto_fetch_limit}/day`}
                                {user.pending_wish_count > 0
                                  ? ` · ${user.pending_wish_count} pending ${
                                      user.pending_wish_count === 1 ? "wish" : "wishes"
                                    }`
                                  : ""}
                              </p>
                              {user.gift_note ? (
                                <p class="small muted reader-note">
                                  “{user.gift_note}”
                                  {user.gift_note_from
                                    ? ` — ${user.gift_note_from}`
                                    : ""}
                                </p>
                              ) : null}
                            </div>
                            <button
                              type="button"
                              class={`btn btn-sm reader-mode-btn${
                                user.change_requests_require_approval
                                  ? " btn-secondary"
                                  : " btn-ghost"
                              }`}
                              disabled={busy}
                              title="Toggle whether this reader's wishes need approval"
                              onClick={() => void handleToggleApproval(user)}
                            >
                              {user.change_requests_require_approval
                                ? "Approval required"
                                : "Direct wishes"}
                            </button>
                          </div>
                          <div class="reader-tile-actions">
                            <button
                              type="button"
                              class="btn btn-secondary btn-sm"
                              disabled={busy}
                              onClick={() => startEditReader(user)}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              class="btn btn-primary btn-sm"
                              disabled={generatingPair}
                              onClick={() => void generatePairCodeForUser(user.id)}
                            >
                              Pair Link
                            </button>
                            {!user.is_primary ? (
                              <button
                                type="button"
                                class="btn btn-secondary btn-sm btn-danger-outline"
                                disabled={busy}
                                onClick={() => void handleDeleteReader(user)}
                              >
                                Remove
                              </button>
                            ) : null}
                          </div>
                        </Fragment>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>

          <div
            class="card stack"
            id="paired-devices-card"
            style={{ marginTop: "1.5rem" }}
          >
            <div class="row-between">
              <div>
                <h3>Remote Access &amp; Paired Devices</h3>
                <p class="muted small" id="device-auth-status-text">
                  {deviceStatusText}
                </p>
              </div>
              <span
                class={`source-status${
                  pairedDevices ? (pairedDevices.auth_enabled ? " on" : " off") : ""
                }`}
                id="device-auth-pill"
              >
                {pairedDevices
                  ? pairedDevices.auth_enabled
                    ? "Protected"
                    : "Open (Local)"
                  : "Checking…"}
              </span>
            </div>

            <div class="search-row pair-code-row" style={{ marginTop: "0.25rem" }}>
              <select
                id="new-pair-user"
                aria-label="Reader for this pairing code"
                value={pairUserId === null ? "" : String(pairUserId)}
                onChange={(event) => {
                  const value = Number(event.currentTarget.value);
                  setPairUserId(Number.isFinite(value) && value > 0 ? value : null);
                }}
              >
                {(users ?? []).map((user) => (
                  <option value={String(user.id)} key={user.id}>
                    {user.display_name}
                    {user.is_primary ? " (Primary)" : ""}
                  </option>
                ))}
              </select>
              <input
                type="text"
                id="new-pair-label"
                placeholder="Optional label (e.g. Wife's iPhone)"
                maxlength={80}
                value={pairLabel}
                onInput={(event) => setPairLabel(event.currentTarget.value)}
              />
              <button
                type="button"
                class="btn btn-primary"
                id="generate-pair-code-btn"
                disabled={generatingPair}
                onClick={() => void handleGeneratePairCode()}
              >
                Generate Pairing Code
              </button>
            </div>

            <div
              id="generated-pair-box"
              class={generatedPair ? "banner banner-success" : "banner banner-success hidden"}
            >
              <div class="stack" style={{ gap: "0.45rem" }}>
                <div class="row-between">
                  <span>
                    One-time pairing code
                    {generatedPair?.user_name ? ` for ${generatedPair.user_name}` : ""}{" "}
                    (valid{" "}
                    <strong id="generated-pair-ttl">
                      {String(generatedPair?.ttl_minutes || 15)}
                    </strong>{" "}
                    min):
                  </span>
                  <button
                    type="button"
                    class="btn btn-sm"
                    id="copy-pair-link-btn"
                    onClick={() => void handleCopyPairLink()}
                  >
                    Copy One-Tap Link
                  </button>
                </div>
                <div
                  id="generated-pair-code"
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: "1.5rem",
                    fontWeight: 600,
                    letterSpacing: "0.14em",
                    cursor: "pointer",
                  }}
                  title="Click to copy pairing code"
                  onClick={() => void handleCopyPairCode()}
                >
                  {generatedPair?.code ?? ""}
                </div>
                <div
                  class="small muted"
                  id="generated-pair-url"
                  style={{ wordBreak: "break-all" }}
                >
                  {generatedPair?.pair_url ?? ""}
                </div>
              </div>
            </div>

            <div id="paired-devices-list" class="stack" style={{ gap: "0.5rem" }}>
              {pairedDevices && pairedDevices.devices.length > 0 ? (
                pairedDevices.devices.map((device) => {
                  const lastSeen = device.last_seen_at
                    ? new Date(device.last_seen_at).toLocaleDateString()
                    : "";
                  return (
                    <div class="source-tile row-between" key={device.id}>
                      <div>
                        <div class="reader-tile-name">
                          <strong>{device.name}</strong>
                          {device.user_name ? (
                            <span class="reader-badge">{device.user_name}</span>
                          ) : null}
                        </div>
                        <p class="small muted" style={{ marginTop: "0.2rem" }}>
                          Last active: {lastSeen || "just now"}
                        </p>
                      </div>
                      <button
                        type="button"
                        class="btn btn-sm revoke-device-btn"
                        data-device-id={device.id}
                        onClick={() => void handleRevokeDevice(device.id)}
                      >
                        Revoke
                      </button>
                    </div>
                  );
                })
              ) : pairedDevices ? (
                <p class="small muted">No paired devices yet.</p>
              ) : null}
            </div>
          </div>

          <div class="card stack" id="admin-password-card" style={{ marginTop: "1.5rem" }}>
            <h3>Admin Password</h3>
            <p class="muted small" id="admin-password-source-note">
              {passwordFromEnv
                ? "Admin password is set via ADMIN_PASSWORD in .env. Update it there to change it."
                : "Change your /admin password below. Changing it signs out other admin sessions."}
            </p>
            <form
              id="admin-change-password-form"
              class={passwordFromEnv ? "two-col hidden" : "two-col"}
              onSubmit={handleChangePassword}
            >
              <div class="field-group">
                <label class="field-label" for="admin-cur-pw">
                  Current Password
                </label>
                <input
                  type="password"
                  id="admin-cur-pw"
                  autocomplete="current-password"
                  required
                  value={currentPassword}
                  onInput={(event) => setCurrentPassword(event.currentTarget.value)}
                />
              </div>
              <div class="field-group">
                <label class="field-label" for="admin-new-pw">
                  New Password (min 6 chars)
                </label>
                <input
                  type="password"
                  id="admin-new-pw"
                  minlength={6}
                  autocomplete="new-password"
                  required
                  value={newPassword}
                  onInput={(event) => setNewPassword(event.currentTarget.value)}
                />
              </div>
              <div class="full-span">
                <button type="submit" class="btn btn-secondary">
                  Update Admin Password
                </button>
              </div>
            </form>
          </div>
        </section>
      </main>

      <div
        id="toast"
        class={toast ? `toast ${toast.error ? "toast-error" : ""}` : "toast hidden"}
      >
        {toast?.msg}
      </div>
    </Fragment>
  );
}

export default AdminApp;
