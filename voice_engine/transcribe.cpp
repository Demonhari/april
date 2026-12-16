// Small in-memory ABI. No CLI, media files, server, network or prompt history.
#include <whisper.h>
#include <cstring>
#include <string>
#include <vector>

extern "C" {
whisper_context * april_load(const char * model) {
    whisper_log_set([](ggml_log_level, const char *, void *) {}, nullptr);
    auto params = whisper_context_default_params();
    params.use_gpu = false;
    return whisper_init_from_file_with_params(model, params);
}

void april_free(whisper_context * context) { whisper_free(context); }

// Automatic mode compares only the two requested languages. A confident
// English Apple result can skip Whisper decoding after language detection.
int april_decode(whisper_context * ctx, const float * pcm, int samples, const char * lang,
                 bool apple_ready, char * output, int capacity) {
    if (!ctx || samples < 1600 || samples > 16000 * 55 || capacity < 2) return -1;
    try {
        const int threads = 4;
        if (!*lang) {
            std::vector<float> scores(whisper_lang_max_id() + 1);
            if (whisper_pcm_to_mel(ctx, pcm, samples, threads) != 0 ||
                whisper_lang_auto_detect(ctx, 0, threads, scores.data()) < 0) return -1;
            const auto en = scores[whisper_lang_id("en")];
            const auto ml = scores[whisper_lang_id("ml")];
            // Short Malayalam inputs can scatter probability over many
            // languages. Only these two are enabled in automatic mode.
            if (ml > en || (en < .10f && !apple_ready)) return ml >= .50f ? 2 : 3;
            if (apple_ready) return 1;
            lang = "en";
        }
        if (whisper_lang_id(lang) < 0) return -1;
        auto params = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
        params.language = lang;
        params.translate = false;
        params.n_threads = threads;
        params.no_context = true;
        params.print_progress = params.print_realtime = params.print_timestamps = false;
        params.print_special = false;
        params.suppress_nst = true;
        params.temperature_inc = 0;
        params.greedy.best_of = 1;
        if (whisper_full(ctx, params, pcm, samples) != 0) return -1;
        std::string result;
        for (int i = 0; i < whisper_full_n_segments(ctx); ++i) {
            if (whisper_full_get_segment_no_speech_prob(ctx, i) >= 0.65f) continue;
            result += whisper_full_get_segment_text(ctx, i);
        }
        if (result.size() >= static_cast<size_t>(capacity)) return -1;
        std::memcpy(output, result.c_str(), result.size() + 1);
        return 0;
    } catch (...) { return -1; }
}
}
