import { useRef, useState } from 'react';
import {
    Bell,
    Megaphone,
    Pencil,
    Play,
    Plus,
    Radio as RadioIcon,
    Sliders,
    Trash2,
    Upload,
    Volume2,
} from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    audioApi,
    gongUrl,
    slotAudioUrl,
    type AnnouncementSlot,
    type RadioStation,
    type SlotPayload,
    type StationPayload,
} from '@/api/audio.api';
import { audioKeys } from '@/api/queryKeys';
import { radioStatusQuery } from '@/features/panel/queries/audio';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Collapsible,
    DateField,
    Input,
    Modal,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import VoicePicker from '@/features/control-panel/sections/audio/VoicePicker';
import QuotaMeter from '@/features/control-panel/sections/audio/QuotaMeter';
import PlaysJournal from '@/features/control-panel/sections/audio/PlaysJournal';
import {
    defaultDay,
    isAhead,
    kyivNow,
    PAST_MOMENT,
    playLine,
    secondsText,
} from '@/features/control-panel/sections/audio/slotPlays';
import { Segmented } from '@/features/control-panel/sections/orders/Segmented';
import { formatStartDate } from '@/lib/date';
import { plural } from '@/lib/plural';
import AudioStatusPanel from '@/features/control-panel/sections/widgets/AudioStatusPanel';
import BroadcastPanel from '@/features/control-panel/sections/widgets/BroadcastPanel';

/**
 * «Звук» — everything the shop floor hears, on one screen.
 *
 * Until 25.08.2026 none of this was in the product. The radio was an MPD
 * instance nobody could reach without SSH; the daily announcements were
 * seventeen mp3 files and a JSON schedule read by a systemd unit, and adding
 * one meant a terminal, a browser tab at ElevenLabs, and scp. The owner asked
 * for the whole errand to become a form.
 *
 * Ordered on 28.08.2026 by what somebody came here to do, urgent first:
 *
 * 1. «Разове оголошення» — say something to the whole shop, now. It lived on
 *    «Огляд» until the owner moved it here, which is where anybody looking for
 *    it would have looked: it is an announcement, and this is the screen about
 *    announcements.
 * 2. «Розклад оголошень» - the day, in the order it happens. Each row says when
 *    it last played and on which device, or why it did not, and the fold under
 *    the list is the journal of all of them («ОГ-1», 24.12.2026).
 * 3. «Налаштування звуку» — the voice and how fast it reads, how loud an
 *    announcement is, how far the radio ducks under it, and which gong goes in
 *    front. Directly under the two cards whose output it governs.
 * 4. «Радіо» — what is playing and how loudly. Last of the four because it is
 *    set once and left alone. MPD stays on the server on purpose, so the music
 *    survives a deploy; the price is that the container reaches it over a port
 *    the plant's firewall may still be closing, and this card says so plainly
 *    instead of showing an empty screen.
 *
 * The speaker self-check lives at the bottom. It used to sit under
 * «Принтери», where it was the only non-printer on a screen about printers;
 * this is the screen it was always about.
 */

// ==========================================
// SHARED BITS
// ==========================================

/** What the file pickers on this screen will take. */
const AUDIO_ACCEPT = 'audio/*';

/**
 * What one synthesis of this text spends at ElevenLabs («К-N14», 11.09.2026):
 * characters, counted the way the server's `len(slot.text)` counts them — by
 * code point, which `Array.from(text)` does and `text.length` does not.
 * Characters, not money: nothing in the repo knows a price per character.
 */
function characterCost(text: string): string {
    const n = Array.from(text).length;
    return `${n} ${plural(n, 'символ', 'символи', 'символів')}`;
}

/**
 * Play bytes the browser was handed rather than a URL it can fetch.
 *
 * Only `preview-text` needs this: its request is a POST, so there is no
 * address to put in an `<audio src>` (which is also why `nginx-ssl.conf`
 * carries `media-src 'self' blob:`). The object URL is revoked when playback
 * ends or fails — a screen somebody spends an afternoon on would otherwise
 * hold on to every preview it ever made.
 */
async function playBlob(blob: Blob): Promise<void> {
    const url = URL.createObjectURL(blob);
    const player = new Audio(url);
    const release = () => URL.revokeObjectURL(url);
    player.addEventListener('ended', release, { once: true });
    player.addEventListener('error', release, { once: true });
    try {
        await player.play();
    } catch (error) {
        release();
        throw error;
    }
}

/**
 * A «choose a file» button, following `AvatarPicker`.
 *
 * The `<input type="file">` is hidden and driven by a `Button`: a bare one
 * renders as an unstyled OS control with an English «No file chosen» beside
 * it. Its value is cleared after every pick, or choosing the same file twice
 * in a row fires no `change` event and the button looks broken.
 */
function FilePickButton({
    label,
    disabled = false,
    isLoading = false,
    onPick,
}: {
    label: string;
    disabled?: boolean;
    isLoading?: boolean;
    onPick: (file: File) => void;
}) {
    const inputRef = useRef<HTMLInputElement>(null);
    return (
        <>
            <Button
                variant="secondary"
                size="sm"
                disabled={disabled}
                isLoading={isLoading}
                onClick={() => inputRef.current?.click()}
            >
                <Upload size={16} aria-hidden="true" />
                {label}
            </Button>
            <input
                ref={inputRef}
                type="file"
                accept={AUDIO_ACCEPT}
                aria-label={label}
                className="hidden"
                onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = '';
                    if (file) onPick(file);
                }}
            />
        </>
    );
}

// ==========================================
// THE RADIO
// ==========================================

const emptyStation = (): StationPayload => ({ name: '', stream_url: '', sort_order: 0 });

function RadioCard() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editing, setEditing] = useState<RadioStation | null>(null);
    const [draft, setDraft] = useState<StationPayload>(emptyStation());
    /** Null until somebody drags the slider; after that it wins over the poll. */
    const [volumeDraft, setVolumeDraft] = useState<number | null>(null);

    const { data: radio, isLoading } = useQuery({
        ...radioStatusQuery(),
        // The radio is a device other things also touch: a watchdog on the
        // server restarts the stream every minute, and the hourly cron
        // refreshes it. A screen that only refreshed on a click would show a
        // station that stopped playing ten minutes ago.
        refetchInterval: 10_000,
    });

    // Derived, not synchronised in an effect: the slider follows the server
    // until somebody grabs it, and then it is theirs. Copying the polled value
    // into state would fight the drag every ten seconds.
    const volume = volumeDraft ?? radio?.volume ?? 0;

    const refresh = () => queryClient.invalidateQueries({ queryKey: audioKeys.radioStatus() });

    const playMutation = useMutation({
        mutationFn: (stationId: number) => audioApi.playStation(stationId),
        onSuccess: (res) => {
            toast.success(res.message);
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося перемкнути станцію'),
    });

    const volumeMutation = useMutation({
        mutationFn: (percent: number) => audioApi.setRadioVolume(percent),
        onError: (error: Error) => {
            toast.error(error.message || 'Не вдалося змінити гучність');
            // The server refused, so the slider must not keep claiming the new
            // number (invariant 29): drop back to whatever the next poll says.
            setVolumeDraft(null);
            void refresh();
        },
    });

    const saveMutation = useMutation({
        mutationFn: (payload: StationPayload) =>
            editing ? audioApi.editStation(editing.id, payload) : audioApi.addStation(payload),
        onSuccess: () => {
            toast.success(editing ? 'Станцію змінено' : 'Станцію додано');
            setModalOpen(false);
            setEditing(null);
            setDraft(emptyStation());
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти станцію'),
    });

    const deleteMutation = useMutation({
        mutationFn: (stationId: number) => audioApi.deleteStation(stationId),
        onSuccess: () => {
            toast.success('Станцію видалено');
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити станцію'),
    });

    const openNew = () => {
        setEditing(null);
        setDraft(emptyStation());
        setModalOpen(true);
    };

    const openEdit = (station: RadioStation) => {
        setEditing(station);
        setDraft({
            name: station.name,
            stream_url: station.stream_url,
            sort_order: station.sort_order,
        });
        setModalOpen(true);
    };

    const removeStation = async (station: RadioStation) => {
        const ok = await confirm({
            title: `Видалити «${station.name}»?`,
            message: 'Станція зникне зі списку. Якщо вона зараз грає - грати не перестане.',
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (ok) deleteMutation.mutate(station.id);
    };

    const stations = radio?.stations ?? [];
    const available = radio?.available ?? false;

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <RadioIcon size={16} aria-hidden="true" />
                        Радіо
                    </span>
                }
                subtitle="Що грає в цеху цілий день"
                action={
                    <Button variant="secondary" size="sm" onClick={openNew}>
                        <Plus size={16} aria-hidden="true" />
                        Станція
                    </Button>
                }
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !available && (
                <p className="mb-4 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    {radio?.reason ??
                        'Радіосервер недоступний - станцію не перемкнути з панелі. Оголошення це не зачіпає.'}
                </p>
            )}

            {!isLoading && available && (
                <div className="mb-5">
                    <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                        <span className="text-ink-muted">Гучність радіо</span>
                        <span className="font-semibold text-ink">{volume}%</span>
                        {radio?.now_playing && (
                            <span className="min-w-0 truncate text-ink-subtle">
                                зараз: {radio.now_playing}
                            </span>
                        )}
                    </div>
                    <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={volume}
                        aria-label="Гучність радіо"
                        className="w-full accent-accent"
                        onChange={(e) => setVolumeDraft(Number(e.target.value))}
                        // Committed when the handle is let go, not on every
                        // pixel: MPD would otherwise get twenty commands per
                        // drag, over a link that is three seconds from being
                        // declared dead.
                        onPointerUp={() => volumeMutation.mutate(volume)}
                        onKeyUp={() => volumeMutation.mutate(volume)}
                        disabled={volumeMutation.isPending}
                    />
                </div>
            )}

            <ul className="flex list-none flex-col gap-2 p-0">
                {stations.map((station) => {
                    const onAir = available && radio?.station_id === station.id;
                    return (
                        <li
                            key={station.id}
                            className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface-raised px-4 py-3"
                        >
                            <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-2">
                                    <span className="truncate font-semibold text-ink">
                                        {station.name}
                                    </span>
                                    {onAir && <Badge tone="success">В ефірі</Badge>}
                                </div>
                                <div className="truncate text-sm text-ink-subtle">
                                    {station.stream_url}
                                </div>
                            </div>
                            <div className="flex shrink-0 gap-2">
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    disabled={!available || onAir || playMutation.isPending}
                                    onClick={() => playMutation.mutate(station.id)}
                                >
                                    <Play size={16} aria-hidden="true" />
                                    Грати
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Змінити «${station.name}»`}
                                    onClick={() => openEdit(station)}
                                >
                                    <Pencil size={16} aria-hidden="true" />
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Видалити «${station.name}»`}
                                    onClick={() => void removeStation(station)}
                                >
                                    <Trash2 size={16} aria-hidden="true" />
                                </Button>
                            </div>
                        </li>
                    );
                })}
            </ul>

            <Modal
                isOpen={modalOpen}
                onClose={() => setModalOpen(false)}
                title={editing ? `Станція «${editing.name}»` : 'Нова станція'}
                size="md"
            >
                <div className="flex flex-col gap-4">
                    <Input
                        label="Назва"
                        value={draft.name}
                        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                        placeholder="Radio ROKS"
                    />
                    <Input
                        label="Адреса потоку"
                        value={draft.stream_url}
                        onChange={(e) => setDraft({ ...draft, stream_url: e.target.value })}
                        placeholder="http://online.radioroks.ua/RadioROKS_HD"
                        hint="Пряме посилання на потік, а не на сторінку радіостанції."
                    />
                    <div className="flex justify-end gap-2">
                        <Button variant="ghost" onClick={() => setModalOpen(false)}>
                            Скасувати
                        </Button>
                        <Button
                            onClick={() => saveMutation.mutate(draft)}
                            isLoading={saveMutation.isPending}
                            disabled={!draft.name.trim() || !draft.stream_url.trim()}
                        >
                            Зберегти
                        </Button>
                    </div>
                </div>
            </Modal>
        </Card>
    );
}

// ==========================================
// THE ANNOUNCEMENTS
// ==========================================

const emptySlot = (): SlotPayload => ({
    time: '10:20',
    text: '',
    enabled: false,
    chime: false,
    gain: null,
    tempo: null,
    play_on: null,
});

/** How often the schedule is one, or one day only («ОГ-2»). */
const REPEAT = [
    { id: 'daily', label: 'Щодня' },
    { id: 'once', label: 'Один раз' },
] as const;

/** The announcements play on the minute, and the line under each says so. */
const SLOTS_REFRESH_MS = 60_000;

/** The bounds of ck_announcement_slots_gain, refused here before the wire. */
const gainOutOfRange = (gain: number | null) => gain !== null && (gain < 100 || gain > 300);

/** The bounds of ck_audio_settings_speech_tempo, same idea. */
const tempoOutOfRange = (tempo: number) => tempo < 60 || tempo > 110;

/**
 * The same bounds one row down: ck_announcement_slots_tempo, where empty is «як загальний».
 *
 * The integer check is not pedantry: the field is `type="number"` with no
 * `step`, so a browser hands back `60.5` happily, the bounds let it through,
 * and the only thing that refuses it is pydantic — in English, on a button
 * that has already been paid for.
 */
const slotTempoOutOfRange = (tempo: number | null) =>
    tempo !== null && (!Number.isInteger(tempo) || tempoOutOfRange(tempo));

/**
 * What the test listen will sound like, said before it is pressed.
 *
 * Three facts, and the button cannot state them for itself: that it plays here
 * and not in the workshop, which speed it will use, and — for a slot holding
 * somebody's own recording — that the speed has nothing to do with that file.
 * The plant-wide number is named only once the settings have actually arrived;
 * printing the `?? 100` fallback would be inventing a figure about a paid call.
 */
const previewHint = (
    tempo: number | null,
    globalTempo: number | null,
    isUploaded: boolean,
): string => {
    const here = 'Звучить лише тут, у цех не піде.';
    const speed =
        tempo !== null
            ? `Темп цього оголошення - ${tempo}%.`
            : globalTempo === null
              ? 'Темп - загальний.'
              : `Темп - загальний, ${globalTempo}%.`;
    return isUploaded ? `${here} ${speed} Ваш запис темп не змінює.` : `${here} ${speed}`;
};

/** What the badge beside a slot says, and why. */
function slotBadge(slot: AnnouncementSlot) {
    if (!slot.has_audio) return <Badge tone="warning">Немає запису</Badge>;
    // Before «застарів», because an uploaded recording is never stale and the
    // server says so — this is the badge that explains why the row has no
    // «Запис застарів» to worry about.
    // The length is what shows that the right file went up («ОГ-1»).
    if (slot.audio_source === 'upload') {
        return (
            <Badge tone="success">
                Свій запис{slot.audio_seconds !== null && ` · ${secondsText(slot.audio_seconds)}`}
            </Badge>
        );
    }
    if (slot.stale) return <Badge tone="warning">Запис застарів</Badge>;
    return <Badge tone="success">Озвучено</Badge>;
}

function ScheduleCard() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editingId, setEditingId] = useState<number | null>(null);
    const [draft, setDraft] = useState<SlotPayload>(emptySlot());
    /** The wording the editor opened on, to tell an edited text from an untouched one. */
    const [savedText, setSavedText] = useState('');
    /** The slot being edited, for the «Свій запис» block. Null while adding one. */
    const [editingSlot, setEditingSlot] = useState<AnnouncementSlot | null>(null);
    /**
     * The recording switch, once somebody has moved it — null until then.
     *
     * Null is not «off»: it means «whatever the rule says», and it is what
     * goes on the wire, so the server applies the same rule rather than
     * trusting a checkbox the panel guessed at.
     */
    const [synthesizeOverride, setSynthesizeOverride] = useState<boolean | null>(null);
    /** «Один раз», kept apart from the date: an emptied date field is not «Щодня». */
    const [once, setOnce] = useState(false);
    /** Whether the date is somebody's choice; until then it follows the time. */
    const [dayChosen, setDayChosen] = useState(false);
    const [dayReadable, setDayReadable] = useState(true);
    /** The form switched the slot on for the picked day; nobody pressed «Увімкнено». */
    const [onForTheDay, setOnForTheDay] = useState(false);
    /** Which row has a button spinning, so one slot's wait does not disable the rest. */
    const [busyId, setBusyId] = useState<number | null>(null);

    const { data: slots = [], isLoading } = useQuery({
        queryKey: audioKeys.slots(),
        queryFn: audioApi.getSlots,
        refetchInterval: SLOTS_REFRESH_MS,
    });
    const now = kyivNow();

    // Shared with SettingsCard below (same key, one request): the editor's
    // loudness slider parks at the plant-wide number while the slot has none
    // of its own, so «як загальна» is a position, not a mystery.
    const { data: settings } = useQuery({
        queryKey: audioKeys.settings(),
        queryFn: audioApi.getSettings,
    });
    const globalGain = settings?.announce_gain ?? 250;
    const globalTempo = settings?.speech_tempo ?? 100;

    const refresh = () => queryClient.invalidateQueries({ queryKey: audioKeys.slots() });

    const dayError =
        once &&
        draft.enabled &&
        draft.play_on !== null &&
        draft.time !== '' &&
        !isAhead(draft.play_on, draft.time, now)
            ? PAST_MOMENT
            : undefined;

    const setTime = (time: string) =>
        setDraft({
            ...draft,
            time,
            play_on: once && !dayChosen && time ? defaultDay(time, kyivNow()) : draft.play_on,
        });

    const setRepeat = (next: 'daily' | 'once') => {
        setOnce(next === 'once');
        setDayChosen(false);
        setDayReadable(true);
        setOnForTheDay(next === 'once' && (onForTheDay || !draft.enabled));
        setDraft({
            ...draft,
            // A day was picked for it to sound on. A new slot opens switched
            // off, and one that has played is off too: saved like that, the
            // day would pass in silence. Back on «Щодня» that press is undone:
            // a slot that was off would otherwise sound every day.
            enabled: next === 'once' || (draft.enabled && !onForTheDay),
            play_on: next === 'once' ? defaultDay(draft.time, kyivNow()) : null,
        });
    };

    /**
     * Whether saving will record, when nobody has said otherwise.
     *
     * The same rule the server applies, shown as a switch so the decision is
     * visible before the money is spent. An uploaded recording is exempt: its
     * text is a caption, and re-reading it would replace a file somebody made.
     *
     * A changed reading speed counts as well as changed words: the speed is
     * baked into the mp3, so a slot saved without re-recording would carry the
     * «Запис застарів» badge over an edit somebody had just made deliberately.
     */
    const autoSynthesize =
        editingSlot === null
            ? draft.text.trim() !== ''
            : (draft.text.trim() !== savedText || draft.tempo !== editingSlot.tempo) &&
              editingSlot.audio_source !== 'upload';
    const willSynthesize = synthesizeOverride ?? autoSynthesize;

    const closeEditor = () => {
        setModalOpen(false);
        setEditingId(null);
        setEditingSlot(null);
        setDraft(emptySlot());
        setSavedText('');
        setSynthesizeOverride(null);
        setOnce(false);
        setDayChosen(false);
        setDayReadable(true);
        setOnForTheDay(false);
    };

    const saveMutation = useMutation({
        mutationFn: (payload: SlotPayload) =>
            editingId === null ? audioApi.addSlot(payload) : audioApi.editSlot(editingId, payload),
        onSuccess: (saved) => {
            // The words are saved either way; the recording is the part that
            // may have failed, and saying so is the whole difference between
            // «збережено» and a slot that will be silent at 10:20.
            if (saved.warning) toast.warning(saved.warning, 10000);
            else toast.success('Оголошення збережено');
            closeEditor();
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти оголошення'),
    });

    const toggleMutation = useMutation({
        // The PUT replaces the whole row, so the toggle sends the slot back
        // whole — a payload without `gain` is how a chosen loudness silently
        // went back to «як загальна», and `tempo` is the same trap one row
        // down.
        mutationFn: ({ slot, enabled }: { slot: AnnouncementSlot; enabled: boolean }) =>
            audioApi.editSlot(slot.id, {
                time: slot.time,
                text: slot.text,
                enabled,
                chime: slot.chime,
                gain: slot.gain,
                tempo: slot.tempo,
                play_on: slot.play_on,
                // No opinion about the recording: the words did not change, so
                // the server's own rule leaves the mp3 alone. Stated rather
                // than omitted, like `gain` above.
                synthesize: null,
            }),
        onSettled: () => setBusyId(null),
        onSuccess: () => void refresh(),
        onError: (error: Error) => {
            toast.error(error.message || 'Не вдалося змінити оголошення');
            void refresh();
        },
    });

    const voiceMutation = useMutation({
        mutationFn: (slotId: number) => audioApi.voiceSlot(slotId),
        onSettled: () => setBusyId(null),
        onSuccess: () => {
            toast.success('Оголошення озвучено');
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося озвучити', 10000),
    });

    const playMutation = useMutation({
        mutationFn: (slotId: number) => audioApi.playSlot(slotId),
        onSettled: () => {
            setBusyId(null);
            // Played or failed, the row's line and the journal both have news.
            void refresh();
            void queryClient.invalidateQueries({ queryKey: audioKeys.plays() });
        },
        onSuccess: (res) => toast.success(res.message),
        onError: (error: Error) => toast.error(error.message || 'Не вдалося відтворити', 10000),
    });

    const deleteMutation = useMutation({
        mutationFn: (slotId: number) => audioApi.deleteSlot(slotId),
        onSuccess: () => {
            toast.success('Оголошення видалено');
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити'),
    });

    const uploadMutation = useMutation({
        mutationFn: ({ slotId, file }: { slotId: number; file: File }) =>
            audioApi.uploadSlotAudio(slotId, file),
        onSuccess: (saved) => {
            // No toast: the route has no sentence to say, so the panel raised
            // an empty green one until 24.12.2026. The badge with the length is
            // the answer. The editor stays open: somebody who has just
            // attached a recording usually wants to hear it, but it must now
            // describe an uploaded slot rather than the one it opened on.
            setEditingSlot((slot) => (slot ? saved : slot));
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося завантажити запис'),
    });

    const previewTextMutation = useMutation({
        mutationFn: ({ text, tempo }: { text: string; tempo: number | null }) =>
            audioApi.previewText(text, tempo),
        onSuccess: (blob) => {
            void playBlob(blob).catch(() => toast.error('Браузер не зміг відтворити запис'));
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося озвучити текст', 10000),
    });

    const openNew = () => {
        closeEditor();
        setModalOpen(true);
    };

    const openEdit = (slot: AnnouncementSlot) => {
        setEditingId(slot.id);
        setEditingSlot(slot);
        setDraft({
            time: slot.time,
            text: slot.text,
            enabled: slot.enabled,
            chime: slot.chime,
            gain: slot.gain,
            tempo: slot.tempo,
            play_on: slot.play_on,
        });
        setSavedText(slot.text);
        setSynthesizeOverride(null);
        setOnce(slot.play_on !== null);
        // A saved date is a choice: moving the time must not move it.
        setDayChosen(slot.play_on !== null);
        setDayReadable(true);
        setOnForTheDay(false);
        setModalOpen(true);
    };

    /** Listen here, at this desk — not in the workshop. */
    const preview = (slot: AnnouncementSlot) => {
        const player = new Audio(slotAudioUrl(slot.id, slot.audio_version));
        player.play().catch(() => toast.error('Браузер не зміг відтворити запис'));
    };

    /**
     * Record this slot, and warn first when that throws something away.
     *
     * For a synthesised slot this is the ordinary retry. For one holding an
     * uploaded recording it is the way back to the machine voice — and the
     * uploaded bytes are the only copy the server has, so it asks.
     */
    const voiceSlot = async (slot: AnnouncementSlot) => {
        if (slot.audio_source === 'upload') {
            const ok = await confirm({
                title: `Замінити ваш запис о ${slot.time}?`,
                message:
                    'Оголошення прочитає синтезатор. Ваш запис зникне - повернути його можна лише завантаживши файл ще раз.',
                confirmLabel: 'Замінити синтезом',
                danger: true,
            });
            if (!ok) return;
        }
        setBusyId(slot.id);
        voiceMutation.mutate(slot.id);
    };

    const removeSlot = async (slot: AnnouncementSlot) => {
        const ok = await confirm({
            title: `Видалити оголошення о ${slot.time}?`,
            message: slot.text,
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (ok) deleteMutation.mutate(slot.id);
    };

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Megaphone size={16} aria-hidden="true" />
                        Розклад оголошень
                    </span>
                }
                subtitle="Що і о котрій говорить гучномовець"
                action={
                    <Button variant="secondary" size="sm" onClick={openNew}>
                        <Plus size={16} aria-hidden="true" />
                        Оголошення
                    </Button>
                }
            />

            {isLoading && <Skeleton lines={5} />}

            {!isLoading && slots.length === 0 && (
                <p className="text-sm text-ink-muted">
                    Розклад порожній. Додайте час і текст - і о цій годині цех це почує.
                </p>
            )}

            {/* A grid and not `flex-wrap`, since 29.08.2026 («кнопки и поля гуляют»):
                a wrapping row sizes every cell to its own contents, so the switch
                and the buttons sat at a different distance from the left edge in
                each of seventeen rows, and the eye had to find them again on every
                line. Four columns share their widths down the whole list. Below
                `sm` the last two wrap underneath, where a phone has no room for
                them beside the text. */}
            <ul className="flex list-none flex-col gap-2 p-0">
                {slots.map((slot) => {
                    const line = playLine(slot, now);
                    return (
                        <li
                            key={slot.id}
                            className="grid grid-cols-[3.5rem_minmax(0,1fr)] items-center gap-x-4 gap-y-3 rounded-lg border border-line bg-surface-raised px-4 py-3 sm:grid-cols-[3.5rem_minmax(0,1fr)_auto_auto]"
                        >
                            <span className="font-mono text-lg font-semibold text-ink tabular-nums">
                                {slot.time}
                            </span>

                            <div className="min-w-0">
                                <div className="truncate text-sm text-ink">{slot.text}</div>
                                <p
                                    className={`m-0 mt-1 text-sm ${
                                        line.tone === 'danger' ? 'text-danger' : 'text-ink-muted'
                                    }`}
                                >
                                    {line.text}
                                </p>
                                <div className="mt-1 flex flex-wrap items-center gap-2">
                                    {slotBadge(slot)}
                                    {slot.play_on !== null && (
                                        <Badge tone="neutral">
                                            Один раз · {formatStartDate(slot.play_on)}
                                        </Badge>
                                    )}
                                    {/* Only on a synthesised slot: an uploaded
                                    recording spent no characters and never
                                    will. */}
                                    {slot.audio_source === 'tts' && (
                                        <span className="text-xs text-ink-muted tnum">
                                            {characterCost(slot.text)}
                                        </span>
                                    )}
                                    {slot.chime && <Badge tone="neutral">З гонгом</Badge>}
                                    {/* Only when the slot overrides the plant-wide
                                    loudness — a badge on all seventeen rows
                                    would say nothing. */}
                                    {slot.gain !== null && (
                                        <Badge tone="neutral">Гучність {slot.gain}%</Badge>
                                    )}
                                    {/* Same rule as the loudness badge beside it:
                                    only the rows that asked for something of
                                    their own. */}
                                    {slot.tempo !== null && (
                                        <Badge tone="neutral">Темп {slot.tempo}%</Badge>
                                    )}
                                </div>
                            </div>

                            <div className="col-span-2 sm:col-span-1">
                                <Switch
                                    checked={slot.enabled}
                                    disabled={busyId === slot.id}
                                    label="Увімкнено"
                                    onChange={(enabled) => {
                                        setBusyId(slot.id);
                                        toggleMutation.mutate({ slot, enabled });
                                    }}
                                />
                            </div>

                            <div className="col-span-2 flex flex-wrap gap-2 sm:col-span-1">
                                {/* Always here, greyed out when there is nothing to
                                do — the button used to appear and disappear,
                                which is what moved everything beside it. An
                                uploaded recording keeps it enabled: that is the
                                way back to the machine voice. */}
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    disabled={
                                        slot.has_audio &&
                                        !slot.stale &&
                                        slot.audio_source !== 'upload'
                                    }
                                    isLoading={busyId === slot.id && voiceMutation.isPending}
                                    onClick={() => void voiceSlot(slot)}
                                >
                                    Озвучити
                                </Button>
                                {/* Also greyed while THIS row is being re-voiced:
                                the bytes are changing on the server, and a ▶
                                mid-flight is how the old recording got heard
                                and reported as «плеє старе». */}
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Прослухати оголошення о ${slot.time}`}
                                    disabled={
                                        !slot.has_audio ||
                                        (busyId === slot.id && voiceMutation.isPending)
                                    }
                                    onClick={() => preview(slot)}
                                >
                                    <Play size={16} aria-hidden="true" />
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    disabled={!slot.has_audio}
                                    isLoading={busyId === slot.id && playMutation.isPending}
                                    onClick={() => {
                                        setBusyId(slot.id);
                                        playMutation.mutate(slot.id);
                                    }}
                                >
                                    <Volume2 size={16} aria-hidden="true" />У цех
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Змінити оголошення о ${slot.time}`}
                                    onClick={() => openEdit(slot)}
                                >
                                    <Pencil size={16} aria-hidden="true" />
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Видалити оголошення о ${slot.time}`}
                                    onClick={() => void removeSlot(slot)}
                                >
                                    <Trash2 size={16} aria-hidden="true" />
                                </Button>
                            </div>
                        </li>
                    );
                })}
            </ul>

            <div className="mt-4">
                <Collapsible title="Журнал відтворень" storageKey="audio_plays_journal">
                    <PlaysJournal />
                </Collapsible>
            </div>

            <Modal
                isOpen={modalOpen}
                onClose={closeEditor}
                title={editingId === null ? 'Нове оголошення' : 'Оголошення'}
                size="md"
            >
                <div className="flex flex-col gap-4">
                    <Input
                        label="Час"
                        type="time"
                        value={draft.time}
                        onChange={(e) => setTime(e.target.value)}
                    />
                    <div className="flex flex-wrap items-start gap-3">
                        <Segmented
                            label="Коли звучить"
                            options={REPEAT}
                            value={once ? 'once' : 'daily'}
                            onChange={setRepeat}
                        />
                        {once && (
                            <div className="w-full sm:w-56">
                                <DateField
                                    aria-label="Дата оголошення"
                                    inputSize="sm"
                                    value={draft.play_on}
                                    min={now.slice(0, 10)}
                                    error={dayError}
                                    onValidityChange={setDayReadable}
                                    onChange={(day) => {
                                        setDayChosen(true);
                                        if (day !== null && !draft.enabled) setOnForTheDay(true);
                                        setDraft({
                                            ...draft,
                                            enabled: day !== null || draft.enabled,
                                            play_on: day,
                                        });
                                    }}
                                />
                            </div>
                        )}
                        {once && (
                            <p className="m-0 w-full text-sm text-ink-subtle">
                                {draft.enabled
                                    ? 'Прозвучить один раз і вимкнеться само.'
                                    : 'Вимкнене: того дня не прозвучить. Увімкніть його нижче.'}
                            </p>
                        )}
                    </div>
                    <div>
                        <label
                            htmlFor="slot-text"
                            className="mb-2 block text-sm font-medium text-ink"
                        >
                            Текст
                        </label>
                        <textarea
                            id="slot-text"
                            className="h-28 w-full resize-none rounded-lg border border-line bg-surface-raised/50 px-5 py-4 text-base text-ink outline-none transition-colors focus:border-accent"
                            placeholder="Увага! Перерва п'ять хвилин."
                            value={draft.text}
                            onChange={(e) => setDraft({ ...draft, text: e.target.value })}
                        />
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                            {/* Asked for on 29.08.2026 in these words:
                                «кнопку прослушивания тестового возле поля текст».
                                Nothing is saved and nothing reaches the workshop —
                                this is the sentence read aloud in this browser, in
                                the house voice and at the speed showing in the
                                editor, so the wording can be judged before it
                                becomes a row.

                                Disabled on a speed the server would refuse: the
                                press is a paid synthesis, and a 422 spends the
                                director's attention to say what the field already
                                shows in red. */}
                            <Button
                                variant="secondary"
                                size="sm"
                                disabled={!draft.text.trim() || slotTempoOutOfRange(draft.tempo)}
                                isLoading={previewTextMutation.isPending}
                                onClick={() =>
                                    previewTextMutation.mutate({
                                        text: draft.text.trim(),
                                        tempo: draft.tempo,
                                    })
                                }
                            >
                                <Play size={16} aria-hidden="true" />
                                Прослухати
                            </Button>
                            <span className="text-sm text-ink-subtle">
                                {previewHint(
                                    draft.tempo,
                                    settings ? globalTempo : null,
                                    editingSlot?.audio_source === 'upload',
                                )}
                            </span>
                        </div>
                        <p className="mt-2 text-sm text-ink-subtle">
                            Саме ці слова синтезатор і промовить.
                        </p>
                    </div>

                    <Switch
                        checked={willSynthesize}
                        onChange={setSynthesizeOverride}
                        label="Озвучити після збереження"
                        description={
                            willSynthesize
                                ? 'Синтезатор перечитає текст - це кілька секунд і платний виклик.'
                                : 'Слова збережуться, запис лишиться той, що є.'
                        }
                    />

                    {/* «Поле куда можно прикрепить свой файл» (owner,
                        29.08.2026). Only for a slot that exists: the route
                        addresses a row, and there is no row until it is
                        saved. */}
                    <div className="rounded-lg border border-line px-4 py-3">
                        <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
                            <span className="text-sm font-medium text-ink">Свій запис</span>
                            {editingSlot?.audio_source === 'upload' && (
                                <Badge tone="success">Зараз звучить ваш запис</Badge>
                            )}
                        </div>
                        {editingSlot === null ? (
                            <p className="text-sm text-ink-subtle">
                                Спочатку збережіть оголошення - тоді сюди можна прикріпити готовий
                                запис замість синтезованого.
                            </p>
                        ) : (
                            <>
                                <div className="flex flex-wrap items-center gap-2">
                                    <FilePickButton
                                        label="Завантажити свій запис"
                                        isLoading={uploadMutation.isPending}
                                        onPick={(file) =>
                                            uploadMutation.mutate({ slotId: editingSlot.id, file })
                                        }
                                    />
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        disabled={!editingSlot.has_audio}
                                        onClick={() => preview(editingSlot)}
                                    >
                                        <Play size={16} aria-hidden="true" />
                                        Прослухати запис
                                    </Button>
                                </div>
                                <p className="mt-2 text-sm text-ink-subtle">
                                    Файл вирівнюється за гучністю, як і синтезовані оголошення.
                                    Текст вище лишається підписом: правка не змінить запис. Кнопка
                                    «Озвучити» в розкладі повертає машинний голос.
                                </p>
                            </>
                        )}
                    </div>
                    <div>
                        <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                            <span className="font-medium text-ink">Гучність цього оголошення</span>
                            <span className="font-semibold text-ink">
                                {draft.gain === null
                                    ? `як загальна - ${globalGain}%`
                                    : `${draft.gain}%`}
                            </span>
                        </div>
                        <input
                            type="range"
                            min={100}
                            max={300}
                            step={10}
                            value={draft.gain ?? globalGain}
                            aria-label="Гучність цього оголошення"
                            className="w-full accent-accent"
                            onChange={(e) => setDraft({ ...draft, gain: Number(e.target.value) })}
                        />
                        <div className="mt-2 flex items-center gap-2">
                            {/* The owner asked (28.08.2026) to type the
                                percentage as digits. The field and the slider
                                are the same value; emptying the field hands
                                the slot back to the plant-wide setting. */}
                            <div className="w-32">
                                <Input
                                    type="number"
                                    inputSize="sm"
                                    min={100}
                                    max={300}
                                    aria-label="Гучність цього оголошення у відсотках"
                                    placeholder="як загальна"
                                    value={draft.gain ?? ''}
                                    error={
                                        gainOutOfRange(draft.gain) ? 'Від 100 до 300' : undefined
                                    }
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            gain:
                                                e.target.value === ''
                                                    ? null
                                                    : Number(e.target.value),
                                        })
                                    }
                                />
                            </div>
                            {draft.gain !== null && (
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => setDraft({ ...draft, gain: null })}
                                >
                                    Як загальна
                                </Button>
                            )}
                        </div>
                        <p className="mt-2 text-sm text-ink-subtle">
                            Порожнє поле - оголошення звучить на загальній гучності й далі йтиме за
                            нею, коли її змінять.
                        </p>
                    </div>
                    {/* Directly under the loudness, and built the same way, because
                        it is the same kind of decision: a plant-wide number this
                        one announcement may step out of. The difference is where
                        it lands — the loudness is applied at playback, the speed
                        is recorded into the mp3 — and the hint says so, since that
                        is what makes saving a new speed cost a synthesis. */}
                    <div>
                        <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                            <span className="font-medium text-ink">Темп цього оголошення</span>
                            <span className="font-semibold text-ink">
                                {draft.tempo === null
                                    ? `як загальний - ${globalTempo}%`
                                    : `${draft.tempo}%`}
                            </span>
                        </div>
                        <input
                            type="range"
                            min={60}
                            max={110}
                            step={5}
                            value={draft.tempo ?? globalTempo}
                            aria-label="Темп цього оголошення"
                            className="w-full accent-accent"
                            onChange={(e) => setDraft({ ...draft, tempo: Number(e.target.value) })}
                        />
                        <div className="mt-2 flex items-center gap-2">
                            <div className="w-32">
                                <Input
                                    type="number"
                                    inputSize="sm"
                                    min={60}
                                    max={110}
                                    aria-label="Темп цього оголошення у відсотках"
                                    placeholder="як загальний"
                                    value={draft.tempo ?? ''}
                                    error={
                                        slotTempoOutOfRange(draft.tempo)
                                            ? 'Від 60 до 110'
                                            : undefined
                                    }
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            tempo:
                                                e.target.value === ''
                                                    ? null
                                                    : Number(e.target.value),
                                        })
                                    }
                                />
                            </div>
                            {draft.tempo !== null && (
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => setDraft({ ...draft, tempo: null })}
                                >
                                    Як загальний
                                </Button>
                            )}
                        </div>
                        {/* The second sentence is true only where the server
                            re-records: an uploaded file is exempt there, and a
                            stored speed does nothing to it until somebody presses
                            «Озвучити». Saying otherwise would be a promise the
                            row does not keep. */}
                        {editingSlot?.audio_source === 'upload' ? (
                            <p className="mt-2 text-sm text-ink-subtle">
                                Порожнє поле - оголошення читатиметься із загальним темпом. Ваш
                                запис темп не змінює: обраний темп почне діяти лише після кнопки
                                «Озвучити».
                            </p>
                        ) : (
                            <p className="mt-2 text-sm text-ink-subtle">
                                Порожнє поле - оголошення читається із загальним темпом і далі йтиме
                                за ним, коли його змінять. Темп записується в озвучення, тож зміна
                                темпу озвучує оголошення наново.
                            </p>
                        )}
                    </div>
                    <Switch
                        checked={draft.chime}
                        onChange={(chime) => setDraft({ ...draft, chime })}
                        label="Гонг перед оголошенням"
                        description="Коротка мелодія, щоб цех підняв голову."
                    />
                    <Switch
                        checked={draft.enabled}
                        onChange={(enabled) => {
                            setOnForTheDay(false);
                            setDraft({ ...draft, enabled });
                        }}
                        label="Увімкнено"
                        description="Вимкнене оголошення зберігається, але не звучить."
                    />
                    <div className="flex justify-end gap-2">
                        <Button variant="ghost" onClick={closeEditor}>
                            Скасувати
                        </Button>
                        <Button
                            onClick={() =>
                                saveMutation.mutate({ ...draft, synthesize: synthesizeOverride })
                            }
                            isLoading={saveMutation.isPending}
                            disabled={
                                !draft.text.trim() ||
                                !draft.time ||
                                (once && (draft.play_on === null || !dayReadable)) ||
                                dayError !== undefined ||
                                gainOutOfRange(draft.gain) ||
                                slotTempoOutOfRange(draft.tempo)
                            }
                        >
                            Зберегти
                        </Button>
                    </div>
                </div>
            </Modal>
        </Card>
    );
}

// ==========================================
// SETTINGS
// ==========================================

function SettingsCard() {
    const toast = useToast();
    const queryClient = useQueryClient();

    // `undefined` means untouched, which is not the same as «no voice chosen»
    // — that is a legitimate saved value, and null is what carries it.
    const [voiceDraft, setVoiceDraft] = useState<string | null | undefined>(undefined);
    const [duckDraft, setDuckDraft] = useState<number | null>(null);
    const [gainDraft, setGainDraft] = useState<number | null>(null);
    const [tempoDraft, setTempoDraft] = useState<number | null>(null);

    const { data: settings, isLoading } = useQuery({
        queryKey: audioKeys.settings(),
        queryFn: audioApi.getSettings,
    });

    const configured = settings?.elevenlabs_configured ?? false;

    const { data: voices = [] } = useQuery({
        queryKey: audioKeys.voices(),
        queryFn: audioApi.getVoices,
        // An outbound call to ElevenLabs. Pointless without a key, and the
        // list of voices on an account does not change during an afternoon.
        enabled: configured,
        staleTime: 1000 * 60 * 30,
    });

    const voiceId = voiceDraft === undefined ? (settings?.voice_id ?? null) : voiceDraft;
    const duckPercent = duckDraft ?? settings?.duck_percent ?? 10;
    const announceGain = gainDraft ?? settings?.announce_gain ?? 250;
    const speechTempo = tempoDraft ?? settings?.speech_tempo ?? 100;
    const savedTempo = settings?.speech_tempo ?? 100;
    const customGong = settings?.custom_gong ?? false;

    /**
     * All four settings go over one PUT, so every save states all four.
     *
     * `done` is what the toast says. Picking a voice saves it on the spot —
     * the row paints a tick the moment it is tapped, and for as long as the
     * only way to keep it was a «Зберегти» button below the ducking slider,
     * that tick was a lie: the choice died on the next reload, and on merely
     * leaving the tab, because an inactive `TabPanel` is unmounted (owner,
     * 28.08.2026). The sliders keep the button — a range input fires on every
     * pixel of the drag, and each one of those would be a PUT and a journal
     * line.
     */
    const saveMutation = useMutation({
        mutationFn: (vars: {
            voice: string | null;
            duck: number;
            gain: number;
            tempo: number;
            done: string;
        }) => audioApi.updateSettings(vars.voice, vars.duck, vars.gain, vars.tempo),
        onSuccess: (_data, vars) => {
            toast.success(vars.done);
            void queryClient.invalidateQueries({ queryKey: audioKeys.settings() });
            // Neither a new house voice nor a new reading speed re-records
            // anything — seventeen slots is seventeen paid calls — but both
            // change which recordings are out of date, and that badge is on
            // the card above.
            void queryClient.invalidateQueries({ queryKey: audioKeys.slots() });
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти'),
    });

    const gongMutation = useMutation({
        mutationFn: (file: File | null) =>
            file ? audioApi.uploadGong(file) : audioApi.deleteGong(),
        onSuccess: (res) => {
            toast.success(res.message);
            void queryClient.invalidateQueries({ queryKey: audioKeys.settings() });
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося змінити гонг'),
    });

    const playGong = () => {
        const version = settings?.gong_version ?? 0;
        const player = new Audio(gongUrl(version));
        // The element swallows the response body on failure, so re-ask through
        // the API client for the server's own sentence — a missing house gong
        // («Штатного гонга немає в образі») is fixable, «не зміг відтворити» is not.
        player.play().catch(async () => toast.error(await audioApi.gongFailure(version)));
    };

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Sliders size={16} aria-hidden="true" />
                        Налаштування звуку
                    </span>
                }
                subtitle="Голос і темп оголошень, їхня гучність, приглушення радіо та гонг"
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !configured && (
                <p className="mb-4 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Синтез мовлення не налаштовано: на сервері немає ключа ElevenLabs. Оголошення
                    поки звучатимуть простішим голосом.
                </p>
            )}

            {!isLoading && (
                <div className="flex flex-col gap-5">
                    {/* Above the voice, which is what spends the characters. */}
                    {configured && <QuotaMeter />}
                    <VoicePicker
                        voices={voices}
                        value={voiceId}
                        disabled={!configured}
                        onChange={(id) => {
                            setVoiceDraft(id);
                            saveMutation.mutate({
                                voice: id,
                                duck: duckPercent,
                                gain: announceGain,
                                tempo: speechTempo,
                                done: 'Голос оголошень збережено',
                            });
                        }}
                    />

                    <div>
                        <div className="mb-2 flex flex-wrap items-center gap-3 text-sm">
                            <span className="font-medium text-ink">Гучність оголошень</span>
                            {/* The slider and the field are the same value —
                                the owner asked to type the percent as digits
                                (28.08.2026), and a range input alone cannot
                                land on 137. */}
                            <div className="w-24">
                                <Input
                                    type="number"
                                    inputSize="sm"
                                    min={100}
                                    max={300}
                                    aria-label="Гучність оголошень у відсотках"
                                    value={announceGain}
                                    error={
                                        gainOutOfRange(announceGain) ? 'Від 100 до 300' : undefined
                                    }
                                    onChange={(e) => setGainDraft(Number(e.target.value))}
                                />
                            </div>
                            <span className="text-ink-muted">%</span>
                        </div>
                        <input
                            type="range"
                            min={100}
                            max={300}
                            step={10}
                            value={announceGain}
                            aria-label="Гучність оголошень"
                            className="w-full accent-accent"
                            onChange={(e) => setGainDraft(Number(e.target.value))}
                        />
                        {/* The honest version of «louder». The recordings are
                            already normalised to −14 LUFS with a peak at
                            −1.5 dBTP, so almost everything above unity is the
                            limiter holding the tops down rather than the
                            announcement genuinely gaining headroom — which is
                            audible as a flatter, harder voice, and is the
                            trade the person moving this slider is making. */}
                        <p className="mt-2 text-sm text-ink-subtle">
                            Наскільки гучніше за сам запис лунає оголошення. 100% - як записано,
                            250% - заводське значення. Вище ≈120% починає працювати обмежувач: голос
                            стає гучнішим, але пласкішим.
                        </p>
                    </div>

                    <div>
                        <div className="mb-2 flex items-baseline gap-3 text-sm">
                            <span className="font-medium text-ink">Приглушення радіо</span>
                            <span className="font-semibold text-ink">{duckPercent}%</span>
                        </div>
                        <input
                            type="range"
                            min={0}
                            max={50}
                            step={5}
                            value={duckPercent}
                            aria-label="Приглушення радіо"
                            className="w-full accent-accent"
                            onChange={(e) => setDuckDraft(Number(e.target.value))}
                        />
                        <p className="mt-2 text-sm text-ink-subtle">
                            Наскільки тихішає радіо, поки звучить оголошення. 10% - і музику ще
                            чути, і слова розбірливі. Вище 50% оголошення знову потоне в музиці.
                        </p>
                    </div>

                    <div>
                        <div className="mb-2 flex flex-wrap items-center gap-3 text-sm">
                            <span className="font-medium text-ink">Темп мовлення</span>
                            <div className="w-24">
                                <Input
                                    type="number"
                                    inputSize="sm"
                                    min={60}
                                    max={110}
                                    aria-label="Темп мовлення у відсотках"
                                    value={speechTempo}
                                    error={
                                        tempoOutOfRange(speechTempo) ? 'Від 60 до 110' : undefined
                                    }
                                    onChange={(e) => setTempoDraft(Number(e.target.value))}
                                />
                            </div>
                            <span className="text-ink-muted">%</span>
                        </div>
                        <input
                            type="range"
                            min={60}
                            max={110}
                            step={5}
                            value={speechTempo}
                            aria-label="Темп мовлення"
                            className="w-full accent-accent"
                            onChange={(e) => setTempoDraft(Number(e.target.value))}
                        />
                        {/* The owner, 29.08.2026: «очень бистро читает».
                            Unlike the two sliders above, this one is baked into
                            the mp3 when a slot is recorded — so it says outright
                            that saving it does not change tonight's
                            announcements, it changes what «Озвучити» produces.
                            Since «К-N12» it also says which announcements: the
                            ones that follow this number, which is no longer all
                            of them. */}
                        <p className="mt-2 text-sm text-ink-subtle">
                            Наскільки повільніше за свій звичайний темп читає синтезатор. 100% - як
                            він читає сам; 85% чутно повільніше. Темп записується разом із голосом:
                            оголошення, які йдуть за загальним темпом, позначаться як застарілі,
                            доки їх не озвучити наново. Оголошень із власним темпом це не зачіпає.
                        </p>
                    </div>

                    <div>
                        <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                            <span className="flex items-center gap-2 font-medium text-ink">
                                <Bell size={16} aria-hidden="true" />
                                Гонг
                            </span>
                            <span className="text-ink-muted">
                                {customGong ? 'зараз ваш запис' : 'зараз штатний'}
                            </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                            <Button variant="ghost" size="sm" onClick={playGong}>
                                <Play size={16} aria-hidden="true" />
                                Прослухати
                            </Button>
                            <FilePickButton
                                label="Завантажити свій"
                                isLoading={gongMutation.isPending}
                                onPick={(file) => gongMutation.mutate(file)}
                            />
                            {/* Only when there is one to undo — the button
                                would otherwise offer to restore what is
                                already playing. */}
                            {customGong && (
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => gongMutation.mutate(null)}
                                >
                                    Повернути стандартний
                                </Button>
                            )}
                        </div>
                        <p className="mt-2 text-sm text-ink-subtle">
                            Коротка мелодія перед оголошеннями, у яких увімкнено «Гонг перед
                            оголошенням». Грає окремо від слів, тож заміна не вимагає переозвучення.
                        </p>
                    </div>

                    <div className="flex justify-end">
                        <Button
                            onClick={() =>
                                saveMutation.mutate({
                                    voice: voiceId,
                                    duck: duckPercent,
                                    gain: announceGain,
                                    tempo: speechTempo,
                                    done:
                                        speechTempo === savedTempo
                                            ? 'Гучність оголошень і приглушення радіо збережено'
                                            : `Темп мовлення - ${speechTempo}%. Записи, що йдуть за загальним темпом, доведеться озвучити наново`,
                                })
                            }
                            isLoading={saveMutation.isPending}
                            disabled={gainOutOfRange(announceGain) || tempoOutOfRange(speechTempo)}
                        >
                            Зберегти налаштування
                        </Button>
                    </div>
                </div>
            )}
        </Card>
    );
}

export default function AudioTab() {
    return (
        <div className="flex flex-col gap-6">
            <BroadcastPanel />
            <ScheduleCard />
            <SettingsCard />
            <RadioCard />
            <AudioStatusPanel />
        </div>
    );
}
