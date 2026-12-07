import { useCallback, useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { toast } from "sonner";
import {
  AlertTriangle,
  BellRing,
  CheckCircle,
  ChevronDown,
  ChevronRight,
  Loader2,
  PhoneMissed,
  RefreshCw,
  Search,
  Users,
  XCircle,
} from "lucide-react";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "../components/ui/select";
import EmptyState from "../components/feedback/EmptyState";
import CallRecordingPlayer from "../components/CallRecordingPlayer";
import { classRemindersAPI } from "../lib/api";
import { formatDateTimeIST } from "../lib/dateUtils";
import { formatDuration } from "../lib/formatDuration";
import { useDebouncedValue } from "../hooks/useDebouncedValue";

const PAGE_SIZE = 50;
const POLL_MS = 20000;

const STATUS_META = {
  pending: { label: "Sending", className: "bg-gray-900/30 text-gray-300 border border-gray-500/30" },
  scheduled: { label: "Waiting to dial", className: "bg-blue-900/30 text-blue-300 border border-blue-500/30" },
  calling: { label: "Calling", className: "bg-cyan-900/30 text-cyan-300 border border-cyan-500/30" },
  answered: { label: "Answered", className: "bg-emerald-900/30 text-emerald-300 border border-emerald-500/30" },
  not_answered: { label: "Not answered", className: "bg-yellow-900/30 text-yellow-300 border border-yellow-500/30" },
  failed: { label: "Failed", className: "bg-red-900/30 text-red-300 border border-red-500/30" },
  rejected: { label: "Invalid data", className: "bg-red-900/30 text-red-300 border border-red-500/30" },
  skipped: { label: "Skipped", className: "bg-gray-900/30 text-gray-300 border border-gray-500/30" },
};

const ATTEMPT_LABELS = {
  completed: "Answered",
  "no-answer": "No answer",
  failed: "Failed",
  "in-progress": "In progress",
  queued: "Dialing",
};

const StatusBadge = ({ status }) => {
  const meta = STATUS_META[status] || { label: status || "Unknown", className: STATUS_META.pending.className };
  return <span className={`px-2.5 py-1 rounded-md text-xs inline-block whitespace-nowrap ${meta.className}`}>{meta.label}</span>;
};

const StatTile = ({ icon: Icon, label, value, iconClass }) => (
  <div className="glass-card rounded-xl p-4 min-w-0">
    <div className={`p-2.5 rounded-lg w-fit mb-3 ${iconClass}`}>
      <Icon className="w-5 h-5" />
    </div>
    <p className="text-[11px] font-semibold uppercase tracking-wide text-[#E8771A]">{label}</p>
    <p className="text-2xl sm:text-3xl font-display text-white tabular-nums mt-2">{value}</p>
  </div>
);

const eventLabel = (event) => {
  const when = formatDateTimeIST(event.received_at, { hour12: true });
  return `${when} · ${event.student_count} student${event.student_count === 1 ? "" : "s"}`;
};

const AttemptList = ({ reminderId }) => {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    classRemindersAPI
      .getCall(reminderId)
      .then(({ data }) => {
        if (!cancelled) setDetail(data);
      })
      .catch(() => {
        if (!cancelled) toast.error("Could not load call attempts");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reminderId]);

  if (loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-[#A3A3A3]">
        <Loader2 className="w-4 h-4 animate-spin" /> Loading attempts…
      </div>
    );
  }
  const attempts = [...(detail?.attempts || [])].sort(
    (a, b) => (b.attempt_number || 0) - (a.attempt_number || 0)
  );
  return (
    <div className="space-y-3">
      {detail?.error ? <p className="text-sm text-red-300">{detail.error}</p> : null}
      {detail?.note ? <p className="text-sm text-[#A3A3A3]">{detail.note}</p> : null}
      {attempts.length === 0 ? (
        <p className="text-sm text-[#A3A3A3]">
          No calls yet. Vaanii dials from the reminder campaign's calling schedule.
        </p>
      ) : (
        attempts.map((attempt) => (
          <div key={attempt.call_id} className="rounded-lg border border-white/10 p-3 space-y-2">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
              <span className="text-white font-medium">Attempt {attempt.attempt_number || "–"}</span>
              <span className="text-[#A3A3A3]">{ATTEMPT_LABELS[attempt.status] || attempt.status}</span>
              <span className="text-[#A3A3A3] tabular-nums">{formatDateTimeIST(attempt.created_at, { hour12: true })}</span>
              {attempt.duration ? (
                <span className="text-[#E8771A] tabular-nums">{formatDuration(attempt.duration)}</span>
              ) : null}
            </div>
            {attempt.summary ? <p className="text-sm text-[#D4D4D4]">{attempt.summary}</p> : null}
            {attempt.recording_url ? (
              <CallRecordingPlayer src={attempt.recording_url} testId={`reminder-recording-${attempt.call_id}`} />
            ) : null}
            {attempt.transcript ? (
              <details className="text-sm text-[#A3A3A3]">
                <summary className="cursor-pointer text-[#E8771A]">Transcript</summary>
                <p className="mt-2 whitespace-pre-wrap">{attempt.transcript}</p>
              </details>
            ) : null}
          </div>
        ))
      )}
    </div>
  );
};

const ReminderRow = ({ row, expanded, onToggle }) => (
  <>
    <tr
      className="border-b border-white/5 hover:bg-white/5 cursor-pointer"
      onClick={onToggle}
      data-testid={`reminder-row-${row.id}`}
    >
      <td className="px-4 py-3">
        <div className="flex items-center gap-2 min-w-0">
          {expanded ? (
            <ChevronDown className="w-4 h-4 text-[#E8771A] shrink-0" />
          ) : (
            <ChevronRight className="w-4 h-4 text-[#A3A3A3] shrink-0" />
          )}
          <span className="text-white text-sm truncate">{row.student_name || "Unknown"}</span>
        </div>
      </td>
      <td className="px-4 py-3 text-[#A3A3A3] text-sm font-mono tabular-nums">{row.phone_e164 || row.phone || "N/A"}</td>
      <td className="px-4 py-3 text-[#A3A3A3] text-sm tabular-nums whitespace-nowrap">
        {row.class_time ? formatDateTimeIST(row.class_time, { hour12: true }) : row.class_time_raw || "N/A"}
      </td>
      <td className="px-4 py-3">
        <StatusBadge status={row.status} />
      </td>
      <td className="px-4 py-3 text-[#A3A3A3] text-sm tabular-nums">{row.attempts_count || 0}</td>
      <td className="px-4 py-3 text-[#A3A3A3] text-sm tabular-nums whitespace-nowrap">
        {row.last_call_at ? formatDateTimeIST(row.last_call_at, { hour12: true }) : "—"}
      </td>
      <td className="px-4 py-3 text-[#A3A3A3] text-sm tabular-nums whitespace-nowrap">
        {formatDateTimeIST(row.created_at, { hour12: true })}
      </td>
    </tr>
    {expanded ? (
      <tr className="border-b border-white/5 bg-white/[0.02]">
        <td colSpan={7} className="px-10 py-4">
          <AttemptList reminderId={row.id} />
        </td>
      </tr>
    ) : null}
  </>
);

const ClassRemindersPage = () => {
  const [status, setStatus] = useState(null);
  const [events, setEvents] = useState([]);
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [statusCounts, setStatusCounts] = useState({});
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [eventFilter, setEventFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedId, setExpandedId] = useState(null);
  const [debouncedSearch] = useDebouncedValue(searchQuery, 350);

  const params = useMemo(
    () => ({
      ...(eventFilter !== "all" ? { event_id: eventFilter } : {}),
      ...(statusFilter !== "all" ? { status: statusFilter } : {}),
      ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
    }),
    [eventFilter, statusFilter, debouncedSearch]
  );

  const loadFirstPage = useCallback(
    async ({ quiet = false } = {}) => {
      if (!quiet) setLoading(true);
      try {
        const [{ data: calls }, { data: eventList }] = await Promise.all([
          classRemindersAPI.getCalls({ ...params, limit: PAGE_SIZE, skip: 0 }),
          classRemindersAPI.getEvents({ limit: 50 }),
        ]);
        setRows(calls.items || []);
        setTotal(calls.total || 0);
        setStatusCounts(calls.status_counts || {});
        setHasMore(Boolean(calls.has_more));
        setEvents(eventList.items || []);
      } catch (error) {
        if (!quiet) toast.error(error?.response?.data?.detail || "Could not load reminders");
      } finally {
        if (!quiet) setLoading(false);
      }
    },
    [params]
  );

  useEffect(() => {
    classRemindersAPI
      .getStatus()
      .then(({ data }) => setStatus(data))
      .catch(() => setStatus(null));
  }, []);

  useEffect(() => {
    loadFirstPage();
  }, [loadFirstPage]);

  useEffect(() => {
    const timer = setInterval(() => loadFirstPage({ quiet: true }), POLL_MS);
    return () => clearInterval(timer);
  }, [loadFirstPage]);

  const handleLoadMore = async () => {
    setLoadingMore(true);
    try {
      const { data } = await classRemindersAPI.getCalls({ ...params, limit: PAGE_SIZE, skip: rows.length });
      setRows((prev) => [...prev, ...(data.items || [])]);
      setHasMore(Boolean(data.has_more));
    } catch {
      toast.error("Could not load more reminders");
    } finally {
      setLoadingMore(false);
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      const { data } = await classRemindersAPI.sync();
      toast.success(data.matched ? `Updated ${data.matched} call${data.matched === 1 ? "" : "s"}` : "Reminders are up to date");
      await loadFirstPage({ quiet: true });
    } catch (error) {
      toast.error(error?.response?.data?.detail || "Could not fetch reminder calls");
    } finally {
      setSyncing(false);
    }
  };

  const counts = useMemo(() => {
    const sum = (...keys) => keys.reduce((n, k) => n + (statusCounts[k] || 0), 0);
    return {
      students: Object.values(statusCounts).reduce((n, v) => n + v, 0),
      answered: sum("answered"),
      notAnswered: sum("not_answered"),
      inProgress: sum("pending", "scheduled", "calling"),
      problems: sum("failed", "rejected", "skipped"),
    };
  }, [statusCounts]);

  const notConfigured = status && (!status.configured || !status.webhook_secret_set);

  return (
    <motion.div className="space-y-8">
      <motion.div
        initial={{ opacity: 0, y: -20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
      >
        <p className="text-[#E8771A] text-sm font-medium tracking-widest uppercase mb-2">Class reminders</p>
        <h1 className="font-serif text-3xl text-white mb-2 tracking-tight">Reminders</h1>
        <p className="text-[#A1A1AA]">Reminder calls to students who had not joined their class</p>
      </motion.div>

      {notConfigured ? (
        <div className="glass-card rounded-xl p-4 flex gap-3 border border-yellow-500/30" data-testid="reminders-config-warning">
          <AlertTriangle className="w-5 h-5 text-yellow-400 shrink-0 mt-0.5" />
          <div className="text-sm text-[#D4D4D4] space-y-1">
            <p className="font-semibold text-white">Reminder calling is not fully set up</p>
            {!status.configured ? <p>Set VAANII_REMINDER_CAMPAIGN_ID on the API to the reminder campaign.</p> : null}
            {!status.webhook_secret_set ? <p>Set KOC_REMINDER_WEBHOOK_SECRET on the API so KOC can send batches.</p> : null}
          </div>
        </div>
      ) : null}

      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 sm:gap-4">
        <StatTile icon={Users} label="Students" value={counts.students} iconClass="bg-[#E8771A]/20 text-[#E8771A]" />
        <StatTile icon={CheckCircle} label="Answered" value={counts.answered} iconClass="bg-emerald-900/30 text-emerald-400" />
        <StatTile icon={PhoneMissed} label="Not answered" value={counts.notAnswered} iconClass="bg-yellow-900/30 text-yellow-400" />
        <StatTile icon={BellRing} label="In progress" value={counts.inProgress} iconClass="bg-blue-900/30 text-blue-400" />
        <StatTile icon={XCircle} label="Failed or invalid" value={counts.problems} iconClass="bg-red-900/30 text-red-400" />
      </div>

      <div className="glass-card rounded-xl p-4">
        <div className="flex items-center gap-3 flex-wrap">
          <Select value={eventFilter} onValueChange={setEventFilter}>
            <SelectTrigger className="w-full sm:w-[260px] bg-[#1A1A1A] border-white/10 text-white" data-testid="reminder-batch-filter">
              <SelectValue placeholder="All batches" />
            </SelectTrigger>
            <SelectContent className="bg-[#1A1A1A] border-white/10 max-h-[50vh]">
              <SelectItem value="all">All batches</SelectItem>
              {events.map((event) => (
                <SelectItem key={event.event_id} value={event.event_id}>
                  {eventLabel(event)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select value={statusFilter} onValueChange={setStatusFilter}>
            <SelectTrigger className="w-full sm:w-[180px] bg-[#1A1A1A] border-white/10 text-white" data-testid="reminder-status-filter">
              <SelectValue placeholder="All statuses" />
            </SelectTrigger>
            <SelectContent className="bg-[#1A1A1A] border-white/10">
              <SelectItem value="all">All statuses</SelectItem>
              {Object.entries(STATUS_META).map(([key, meta]) => (
                <SelectItem key={key} value={key}>
                  {meta.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <div className="relative flex-1 max-w-md">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#525252]" />
            <Input
              placeholder="Search by name or phone..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="pl-10 bg-[#1A1A1A] border-white/10 text-white placeholder:text-[#525252] focus-visible:ring-[#E8771A]/40 focus-visible:border-[#E8771A]/40"
            />
          </div>

          <Button
            type="button"
            variant="outline"
            onClick={handleSync}
            disabled={syncing || !status?.configured}
            className="ml-auto bg-[#1A1A1A] border-white/10 text-white hover:bg-[#E8771A]/10 hover:text-[#E8771A] hover:border-[#E8771A]/40 gap-2"
            data-testid="reminders-sync-btn"
          >
            <RefreshCw className={`w-4 h-4 ${syncing ? "animate-spin" : ""}`} />
            {syncing ? "Fetching…" : "Fetch call results"}
          </Button>
        </div>
      </div>

      <div className="glass-card rounded-xl overflow-hidden">
        <div className="p-4 border-b border-white/10">
          <h2 className="text-lg font-semibold text-white tracking-tight">Reminder history</h2>
          <p className="text-sm text-[#A3A3A3]">
            <span className="tabular-nums">{total.toLocaleString()}</span> student{total === 1 ? "" : "s"} found
          </p>
        </div>

        {loading ? (
          <div className="flex items-center justify-center gap-2 py-16 text-[#A3A3A3]">
            <Loader2 className="w-5 h-5 animate-spin" /> Loading reminders…
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            icon={BellRing}
            title="No reminders yet"
            description="When KOC sends the students who have not joined class, each one shows up here with their call results."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[960px] text-left">
              <thead className="bg-[#141414] border-b border-white/10">
                <tr>
                  {["Student", "Phone", "Class time", "Status", "Attempts", "Last call", "Received"].map((h) => (
                    <th key={h} className="px-4 py-3 text-[11px] uppercase tracking-widest text-[#E8771A] font-semibold whitespace-nowrap">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <ReminderRow
                    key={row.id}
                    row={row}
                    expanded={expandedId === row.id}
                    onToggle={() => setExpandedId((prev) => (prev === row.id ? null : row.id))}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}

        {rows.length > 0 && hasMore ? (
          <div className="p-4 flex justify-center border-t border-white/10">
            <Button
              type="button"
              variant="outline"
              onClick={handleLoadMore}
              disabled={loadingMore}
              className="border-[#E8771A]/40 text-[#E8771A] hover:bg-[#E8771A]/10 btn-tactile"
            >
              {loadingMore ? "Loading…" : "Load more"}
            </Button>
          </div>
        ) : null}
      </div>
    </motion.div>
  );
};

export default ClassRemindersPage;
