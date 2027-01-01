// A small video player on FFmpeg: one thread for the picture, one for the sound, and as few pictures in memory as the
// file allows. The picture is scaled to its box on the screen before it leaves this file.
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/imgutils.h>
#include <libavutil/mem.h>
#include <libavutil/pixdesc.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>
#include <pthread.h>
#include <pulse/simple.h>
#include <math.h>
#include <time.h>

typedef uint8_t *(*Give)(void *user, int w, int h);   // room for one RGB picture
typedef void (*Done)(void *user);
typedef struct PacketList { AVPacket *p; struct PacketList *next; } PacketList;
struct File;
typedef struct Player {
    char *path; struct File *file; Give give; Done done; void *user;
    pthread_mutex_t m; pthread_cond_t c; pthread_t video, sound; int has_sound;
    int quit, playing, w, h, redraw, gen, drawn, late, hold, opened, bad, heavy, mute, cover; double target, length, rate; long budget;
    double at, since;                                   // the clock: this second of the video, at this moment
} Player;
typedef struct File { AVFormatContext *f; pthread_mutex_t m; PacketList *line[2]; int stream[2], gen, ended; } File;
typedef struct Reader { File *file; int side; AVCodecContext *d; double base, start; AVPacket *p; int flushed; } Reader;

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static double clock_now(Player *p) { return p->playing && p->since ? p->at + (now() - p->since) * p->rate : p->at; }
static void clock_set(Player *p, double at) { p->at = at; p->since = p->playing && !p->hold ? now() : 0; }
static void nap(Player *p, double s) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); long n = t.tv_nsec + (long)(s * 1e9); t.tv_sec += n / 1000000000; t.tv_nsec = n % 1000000000;
    pthread_cond_timedwait(&p->c, &p->m, &t);
}
static void line_clear(File *x) { for (int i = 0; i < 2; i++) while (x->line[i]) { PacketList *l = x->line[i]; x->line[i] = l->next; av_packet_free(&l->p); free(l); } }
// Nobody reads this side any more: what's in its line goes, and nothing is added to it
static void side_off(File *x, int i) { pthread_mutex_lock(&x->m); if (x->stream[i] >= 0) x->f->streams[x->stream[i]]->discard = AVDISCARD_ALL; x->stream[i] = -1; while (x->line[i]) { PacketList *l = x->line[i]; x->line[i] = l->next; av_packet_free(&l->p); free(l); } pthread_mutex_unlock(&x->m); }
static int given_up(void *p) { return ((Player *)p)->quit; }   // so closing never waits for a slow network
static File *file_open(Player *p, const char *path) {
    File *x = calloc(1, sizeof *x); pthread_mutex_init(&x->m, NULL); x->f = avformat_alloc_context(); x->f->interrupt_callback = (AVIOInterruptCB){ given_up, p };
    if (avformat_open_input(&x->f, path, NULL, NULL) < 0) { free(x); return NULL; }
    x->f->probesize = 1 << 20; avformat_find_stream_info(x->f, NULL);
    x->stream[0] = av_find_best_stream(x->f, AVMEDIA_TYPE_VIDEO, -1, -1, NULL, 0); x->stream[1] = av_find_best_stream(x->f, AVMEDIA_TYPE_AUDIO, -1, -1, NULL, 0);
    for (int i = 0; i < (int)x->f->nb_streams; i++) x->f->streams[i]->discard = i == x->stream[0] || i == x->stream[1] ? AVDISCARD_DEFAULT : AVDISCARD_ALL;
    return x;
}
static void file_close(File *x) { if (x) { line_clear(x); avformat_close_input(&x->f); free(x); } }
static void reader_close(Reader *r) { av_packet_free(&r->p); avcodec_free_context(&r->d); }
static int reader_open(Reader *r, File *x, int side) {
    memset(r, 0, sizeof *r); if (!x || x->stream[side] < 0) return 0;
    AVStream *st = x->f->streams[x->stream[side]]; const AVCodec *codec = avcodec_find_decoder(st->codecpar->codec_id); if (!codec) return 0;
    r->file = x; r->side = side; r->d = avcodec_alloc_context3(codec); avcodec_parameters_to_context(r->d, st->codecpar);
    const char *n = getenv("PHANTOM_DECODE_THREADS"); r->d->thread_count = n ? atoi(n) : 1;
    r->d->pkt_timebase = st->time_base; r->base = av_q2d(st->time_base); r->start = st->start_time == AV_NOPTS_VALUE ? 0 : st->start_time * r->base; r->p = av_packet_alloc();
    if (avcodec_open2(r->d, codec, NULL) < 0) { reader_close(r); return 0; }
    return 1;
}
static void reader_seek(Reader *r, double t, int gen) { // the first of the two threads moves the file, the other only starts afresh
    File *x = r->file; int s = x->stream[0] >= 0 ? 0 : 1; pthread_mutex_lock(&x->m);
    if (x->gen != gen) { x->gen = gen; line_clear(x); x->ended = 0; AVStream *st = x->f->streams[x->stream[s]]; av_seek_frame(x->f, x->stream[s], (int64_t)(t / av_q2d(st->time_base)) + (st->start_time == AV_NOPTS_VALUE ? 0 : st->start_time), AVSEEK_FLAG_BACKWARD); }
    pthread_mutex_unlock(&x->m); avcodec_flush_buffers(r->d); r->flushed = 0;
}
static int next_packet(Reader *r) {
    File *x = r->file; int got = 0; pthread_mutex_lock(&x->m); av_packet_unref(r->p);
    while (!got) {
        PacketList *l = x->line[r->side];
        if (l) { x->line[r->side] = l->next; av_packet_move_ref(r->p, l->p); av_packet_free(&l->p); free(l); got = 1; break; }
        if (x->ended || av_read_frame(x->f, r->p) < 0) { x->ended = 1; break; }
        if (r->p->stream_index == x->stream[r->side]) { got = 1; break; }
        int o = !r->side; if (r->p->stream_index != x->stream[o]) { av_packet_unref(r->p); continue; }
        PacketList *n = calloc(1, sizeof *n), **end = &x->line[o]; n->p = av_packet_alloc(); av_packet_move_ref(n->p, r->p); while (*end) end = &(*end)->next; *end = n;
    }
    pthread_mutex_unlock(&x->m); return got;
}
static int next_frame(Reader *r, AVFrame *f) { // 1 = a frame, 0 = the end
    for (;;) {
        int e = avcodec_receive_frame(r->d, f);
        if (e >= 0) return 1;
        if (e != AVERROR(EAGAIN) || r->flushed) return 0;
        if (next_packet(r)) avcodec_send_packet(r->d, r->p); else { r->flushed = 1; avcodec_send_packet(r->d, NULL); }
        av_packet_unref(r->p);
    }
}
// For files that are too heavy: whole pictures only, one at a time, and nothing kept in between. The video moves in steps.
static void keyframes_only(Reader *r) {
    AVStream *st = r->file->f->streams[r->file->stream[0]]; avcodec_free_context(&r->d);
    r->d = avcodec_alloc_context3(avcodec_find_decoder(st->codecpar->codec_id)); avcodec_parameters_to_context(r->d, st->codecpar); r->d->thread_count = 1; r->d->pkt_timebase = st->time_base; avcodec_open2(r->d, NULL, NULL);
}
static int next_keyframe(Reader *r, AVFrame *f) {
    av_frame_unref(f);
    while (next_packet(r)) {
        if (!(r->p->flags & AV_PKT_FLAG_KEY)) continue;
        avcodec_flush_buffers(r->d); int sent = avcodec_send_packet(r->d, r->p); av_packet_unref(r->p); avcodec_send_packet(r->d, NULL);
        if (sent >= 0 && avcodec_receive_frame(r->d, f) >= 0) return 1;
    }
    return 0;
}
static double when(Reader *r, AVFrame *f) { return f->best_effort_timestamp == AV_NOPTS_VALUE ? 0 : f->best_effort_timestamp * r->base - r->start; }

typedef struct Scaled { uint8_t *data; unsigned size; } Scaled;
static void draw(Player *p, struct SwsContext **sws, Scaled *s, AVFrame *f, int w, int h) {
    if (!f->width || w < 16 || h < 16) return;
    double sar = f->sample_aspect_ratio.num ? av_q2d(f->sample_aspect_ratio) : 1, kw = w / (f->width * sar), kh = (double)h / f->height, k = p->cover ? FFMAX(kw, kh) : FFMIN(kw, kh);
    int iw = FFMIN(w, (int)(f->width * sar * k + .5)), ih = FFMIN(h, (int)(f->height * k + .5)), sw = FFMIN(f->width, (int)(iw / k / sar + 1) & ~1), sh = FFMIN(f->height, (int)(ih / k + 1) & ~1), sx = (f->width - sw) / 2 & ~1, sy = (f->height - sh) / 2 & ~1;
    const uint8_t *src[4] = { 0 }; const AVPixFmtDescriptor *pix = av_pix_fmt_desc_get(f->format);   // the part of the picture that's shown
    for (int i = 0; i < 4 && f->data[i]; i++) { int part = i == 1 || i == 2, step = 1; for (int c = 0; c < pix->nb_components; c++) if (pix->comp[c].plane == i) step = FFMAX(step, pix->comp[c].step); src[i] = f->data[i] + (sy >> (part ? pix->log2_chroma_h : 0)) * f->linesize[i] + (sx >> (part ? pix->log2_chroma_w : 0)) * step; }
    *sws = sws_getCachedContext(*sws, sw, sh, f->format, iw, ih, AV_PIX_FMT_RGB24, SWS_BILINEAR, NULL, NULL, NULL);
    if (!*sws) return;
    const int *cs = sws_getCoefficients(f->colorspace == AVCOL_SPC_UNSPECIFIED ? (f->height >= 720 ? SWS_CS_ITU709 : SWS_CS_DEFAULT) : (int)f->colorspace);
    sws_setColorspaceDetails(*sws, cs, f->color_range == AVCOL_RANGE_JPEG, cs, 1, 0, 1 << 16, 1 << 16);
    // FFmpeg writes in whole blocks, past the end of a row and of the last one, so it gets a roomier picture of its own
    int line[4] = { FFALIGN(iw * 3 + 64, 64) }; av_fast_malloc(&s->data, &s->size, (size_t)line[0] * (ih + 2) + 64); if (!s->data) return;
    sws_scale(*sws, src, f->linesize, 0, sh, (uint8_t *[4]){ s->data }, line);
    uint8_t *out = p->give(p->user, w, h); if (!out) return;
    out += (size_t)((h - ih) / 2) * w * 3 + ((w - iw) / 2) * 3; for (int y = 0; y < ih; y++) memcpy(out + (size_t)y * w * 3, s->data + (size_t)y * line[0], iw * 3);
    p->done(p->user);
}
static void *video_main(void *arg) {
    Player *p = arg; Reader r; struct SwsContext *sws = NULL; Scaled scaled = { 0 }; AVFrame *f = av_frame_alloc(); int gen = -1, have = 0;
    File *x = file_open(p, p->path); if (x) x->f->interrupt_callback = (AVIOInterruptCB){ given_up, p };
    pthread_mutex_lock(&p->m); p->file = x; if (x && x->f->duration > 0) p->length = x->f->duration / 1e6; pthread_mutex_unlock(&p->m);
    int fine = reader_open(&r, x, 0);
    // A first look: how much memory do this file's pictures need? Shown one by one when that's too much.
    if (fine) {
        AVCodecParameters *c = x->f->streams[x->stream[0]]->codecpar; double one = c->width * (double)c->height * 1.5;
        if (one * 5 > p->budget) p->heavy = 1; else if (next_frame(&r, f)) { have = 1; if (one * (r.d->refs + r.d->has_b_frames + 3) > p->budget) p->heavy = 1; }
        if (p->heavy) { av_frame_unref(f); keyframes_only(&r); have = 0; reader_seek(&r, 0, 0); pthread_mutex_lock(&x->m); line_clear(x); av_seek_frame(x->f, x->stream[0], 0, AVSEEK_FLAG_BACKWARD); pthread_mutex_unlock(&x->m); }
    }
    pthread_mutex_lock(&p->m); p->opened = 1; p->bad = !fine; pthread_cond_broadcast(&p->c);
    if (!fine) { pthread_mutex_unlock(&p->m); av_frame_free(&f); return NULL; }
    while (!p->quit) {
        double target = p->target;
        if (gen != p->gen) { // start, or he picked another place: show that picture at once
            int first = gen < 0 && !p->gen; gen = p->gen; pthread_mutex_unlock(&p->m);
            if (!first) reader_seek(&r, target, gen);
            if (!first || !have) while ((have = p->heavy ? next_keyframe(&r, f) : next_frame(&r, f)) && !p->quit && !p->heavy && when(&r, f) < target - 0.001) {}
            pthread_mutex_lock(&p->m); if (gen != p->gen) continue;
            p->redraw = 1;
        }
        if (p->redraw && have) { p->redraw = 0; int w = p->w, h = p->h; pthread_mutex_unlock(&p->m); draw(p, &sws, &scaled, f, w, h); pthread_mutex_lock(&p->m); continue; }
        if (!p->playing || !have) { if (p->playing && !have && (!p->heavy || clock_now(p) >= p->length)) { p->at = p->length; p->playing = 0; } else if (p->playing) { nap(p, 0.2); continue; } pthread_cond_wait(&p->c, &p->m); continue; }
        pthread_mutex_unlock(&p->m); have = p->heavy ? next_keyframe(&r, f) : next_frame(&r, f); pthread_mutex_lock(&p->m);
        if (!have) continue;
        double t = when(&r, f), wait;
        while (!p->quit && gen == p->gen && p->playing && !p->redraw && (wait = (t - clock_now(p)) / p->rate) > 0.001) nap(p, FFMIN(wait, 0.5));
        if (gen == p->gen) { if (clock_now(p) - t < 0.1 * p->rate || p->heavy) p->redraw = 1, p->drawn++; else p->late++; }    // too late: skip drawing it
    }
    pthread_mutex_unlock(&p->m); av_frame_free(&f); sws_freeContext(sws); av_freep(&scaled.data); reader_close(&r); return NULL;
}
// Faster or slower without changing the voice: 30 ms pieces, each laid over the last where the two fit best
typedef struct Stretch { int16_t *in; int n, room; int16_t tail[2 * 480]; int primed; } Stretch;
enum { PIECE = 1440, OVER = 480, LOOK = 480 };
static int stretch(Stretch *s, double rate, const int16_t *add, int n, int16_t **out, int *room) {
    if (s->n + n > s->room) { s->room = s->n + n + 4096; s->in = realloc(s->in, s->room * 4); }
    memcpy(s->in + 2 * s->n, add, n * 4); s->n += n; int at = 0, made = 0;
    while (at + PIECE + OVER + LOOK + (int)(PIECE * rate) < s->n) {
        int best = 0;
        if (s->primed) { double top = -1e30; for (int o = 0; o < LOOK; o += 4) { double sum = 0, own = 1; for (int i = 0; i < OVER; i += 4) { double a = s->tail[2 * i], b = s->in[2 * (at + o + i)]; sum += a * b; own += b * b; } sum /= sqrt(own); if (sum > top) top = sum, best = o; } }
        if (made + PIECE > *room) { *room = made + PIECE + 4096; *out = realloc(*out, *room * 4); }
        const int16_t *from = s->in + 2 * (at + best); int16_t *to = *out + 2 * made; memcpy(to, from, PIECE * 4);
        if (s->primed) for (int i = 0; i < OVER; i++) for (int c = 0; c < 2; c++) to[2 * i + c] = (s->tail[2 * i + c] * (OVER - i) + from[2 * i + c] * i) / OVER;
        memcpy(s->tail, from + 2 * PIECE, OVER * 4); s->primed = 1; made += PIECE; at += (int)(PIECE * rate);
    }
    memmove(s->in, s->in + 2 * at, (s->n - at) * 4); s->n -= at; return made;
}
static void *sound_main(void *arg) {
    Player *p = arg; Reader r; int gen = 0; AVFrame *f = av_frame_alloc(); struct SwrContext *swr = NULL; int16_t *buf = NULL; int room = 0;
    pa_sample_spec spec = { .format = PA_SAMPLE_S16LE, .rate = 48000, .channels = 2 }; pa_buffer_attr attr = { -1, 48000 * 4 / 8, 48000 * 4 / 20, -1, -1 }; pa_simple *out = NULL; Stretch fast = { 0 }; int16_t *quick = NULL; int quick_room = 0;
    pthread_mutex_lock(&p->m); while (!p->opened && !p->quit) pthread_cond_wait(&p->c, &p->m); int none = p->quit || !p->file; pthread_mutex_unlock(&p->m);
    if (none || !reader_open(&r, p->file, 1)) { if (!none) side_off(p->file, 1); pthread_mutex_lock(&p->m); p->hold = 0; clock_set(p, p->at); pthread_cond_broadcast(&p->c); pthread_mutex_unlock(&p->m); av_frame_free(&f); return NULL; }
    AVChannelLayout stereo = AV_CHANNEL_LAYOUT_STEREO;
    pthread_mutex_lock(&p->m); p->has_sound = 1;
    while (!p->quit) {
        if (!p->playing) { if (out) { pthread_mutex_unlock(&p->m); pa_simple_flush(out, NULL); pthread_mutex_lock(&p->m); if (p->playing) continue; } pthread_cond_wait(&p->c, &p->m); continue; }
        double target = p->target;
        if (gen != p->gen) { gen = p->gen; pthread_mutex_unlock(&p->m); reader_seek(&r, target, gen); if (out) pa_simple_flush(out, NULL); fast.n = fast.primed = 0; pthread_mutex_lock(&p->m); continue; }
        double rate = p->rate; int mute = p->mute; pthread_mutex_unlock(&p->m);
        if (!out && !(out = pa_simple_new(NULL, "Phantom", PA_STREAM_PLAYBACK, NULL, "Video", &spec, NULL, &attr, NULL))) { pthread_mutex_lock(&p->m); break; }
        if (!next_frame(&r, f)) { pthread_mutex_lock(&p->m); if (gen == p->gen) { if (p->hold) { p->hold = 0; clock_set(p, p->at); pthread_cond_broadcast(&p->c); } pthread_cond_wait(&p->c, &p->m); } continue; }
        double t = when(&r, f), len = (double)f->nb_samples / f->sample_rate;
        if (!swr && (swr_alloc_set_opts2(&swr, &stereo, AV_SAMPLE_FMT_S16, 48000, &f->ch_layout, f->format, f->sample_rate, 0, NULL) < 0 || swr_init(swr) < 0)) { pthread_mutex_lock(&p->m); break; }
        int max = swr_get_out_samples(swr, f->nb_samples); if (max > room) { room = max; buf = realloc(buf, room * 4); }
        int n = swr_convert(swr, (uint8_t *[]){ (uint8_t *)buf }, room, (const uint8_t **)f->extended_data, f->nb_samples);
        if (n > 0 && t + len > target) {
            int16_t *say = buf; double left = 0; if (rate != 1) { n = stretch(&fast, rate, buf, n, &quick, &quick_room); say = quick; left = fast.n / 48000.0; } else fast.n = fast.primed = 0;
            if (mute) memset(say, 0, n * 4);
            if (n && pa_simple_write(out, say, n * 4, NULL) < 0) { pthread_mutex_lock(&p->m); break; }   // the sound went away
            double lag = pa_simple_get_latency(out, NULL) / 1e6 * rate + left;
            pthread_mutex_lock(&p->m); if (gen == p->gen && p->playing) { double heard = t + len - lag; if (heard > target + (p->hold ? 0.01 : 0))   /* not before the sound card has really started */  { int held = p->hold; p->hold = 0; clock_set(p, heard); if (held) pthread_cond_broadcast(&p->c); } }
        } else pthread_mutex_lock(&p->m);
    }
    p->has_sound = 0; if (p->hold) { p->hold = 0; clock_set(p, p->at); pthread_cond_broadcast(&p->c); }
    pthread_mutex_unlock(&p->m); side_off(p->file, 1); if (out) pa_simple_free(out); swr_free(&swr); free(buf); free(fast.in); free(quick); av_frame_free(&f); reader_close(&r); return NULL;
}

Player *pl_open(const char *path, int w, int h, long budget, Give give, Done done, void *user) {
    av_log_set_level(AV_LOG_ERROR);
    Player *p = calloc(1, sizeof *p); p->path = strdup(path); p->give = give; p->done = done; p->user = user; p->w = w; p->h = h; p->budget = budget; p->rate = 1;
    pthread_condattr_t a; pthread_condattr_init(&a); pthread_condattr_setclock(&a, CLOCK_MONOTONIC); pthread_cond_init(&p->c, &a); pthread_mutex_init(&p->m, NULL);
    pthread_attr_t s; pthread_attr_init(&s); pthread_attr_setstacksize(&s, 1 << 20);
    pthread_create(&p->video, &s, video_main, p); pthread_create(&p->sound, &s, sound_main, p); return p;
}
void pl_play(Player *p, int on) { pthread_mutex_lock(&p->m); if (on != p->playing) { double t = clock_now(p); if (on && p->length > 0 && t >= p->length - 0.05) { t = 0; p->target = 0; p->gen++; } p->playing = on; p->hold = on && (p->has_sound || !p->opened); clock_set(p, t); } pthread_cond_broadcast(&p->c); pthread_mutex_unlock(&p->m); }
void pl_seek(Player *p, double t) { pthread_mutex_lock(&p->m); p->target = t < 0 ? 0 : t; p->gen++; p->hold = p->playing && p->has_sound; clock_set(p, p->target); pthread_cond_broadcast(&p->c); pthread_mutex_unlock(&p->m); }
void pl_resize(Player *p, int w, int h) { pthread_mutex_lock(&p->m); if (w != p->w || h != p->h) { p->w = w; p->h = h; p->redraw = 1; pthread_cond_broadcast(&p->c); } pthread_mutex_unlock(&p->m); }
void pl_rate(Player *p, double r) { pthread_mutex_lock(&p->m); double t = clock_now(p); p->rate = r; clock_set(p, t); pthread_cond_broadcast(&p->c); pthread_mutex_unlock(&p->m); }
void pl_cover(Player *p, int on) { pthread_mutex_lock(&p->m); p->cover = on; p->redraw = 1; pthread_cond_broadcast(&p->c); pthread_mutex_unlock(&p->m); }
void pl_mute(Player *p, int on) { pthread_mutex_lock(&p->m); p->mute = on; pthread_mutex_unlock(&p->m); }
// state: 1 opened, 2 can't be played, 4 too heavy to play smoothly
int pl_times(Player *p, double *at, double *length, int *playing) { pthread_mutex_lock(&p->m); *at = clock_now(p); *length = p->length; *playing = p->playing; int s = (p->opened ? 1 : 0) | (p->bad ? 2 : 0) | (p->heavy ? 4 : 0); pthread_mutex_unlock(&p->m); return s; }
void pl_close(Player *p) { pthread_mutex_lock(&p->m); p->quit = 1; pthread_cond_broadcast(&p->c); pthread_mutex_unlock(&p->m); pthread_join(p->video, NULL); pthread_join(p->sound, NULL);
    if (getenv("PHANTOM_STATS")) fprintf(stderr, "pictures shown %d, skipped %d, stopped at %.1f s\n", p->drawn, p->late, clock_now(p));
    file_close(p->file); free(p->path); free(p); }
