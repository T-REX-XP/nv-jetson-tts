#include <onnxruntime_cxx_api.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

using Clock = std::chrono::steady_clock;

struct Input {
    std::string name;
    std::vector<int64_t> tokens;
    std::vector<int64_t> stress;
};

std::vector<Input> read_inputs(const std::string& path) {
    std::ifstream file(path);
    if (!file) throw std::runtime_error("Cannot open " + path);
    std::vector<Input> inputs;
    std::string name;
    size_t count;
    while (file >> name >> count) {
        Input input{name, std::vector<int64_t>(count), std::vector<int64_t>(count)};
        for (auto& token : input.tokens) file >> token;
        for (auto& mark : input.stress) file >> mark;
        if (!file || count == 0 || count > 512) throw std::runtime_error("Invalid input " + name);
        inputs.push_back(std::move(input));
    }
    if (inputs.empty()) throw std::runtime_error("No inputs");
    return inputs;
}

void write_wav(const std::string& path, const float* samples, size_t count) {
    std::ofstream output(path, std::ios::binary);
    auto u16 = [&output](uint16_t value) { output.write(reinterpret_cast<const char*>(&value), 2); };
    auto u32 = [&output](uint32_t value) { output.write(reinterpret_cast<const char*>(&value), 4); };
    output.write("RIFF", 4);
    u32(static_cast<uint32_t>(36 + count * 2));
    output.write("WAVEfmt ", 8);
    u32(16);
    u16(1); u16(1); u32(24000); u32(48000); u16(2); u16(16);
    output.write("data", 4);
    u32(static_cast<uint32_t>(count * 2));
    float peak = 0.99f;
    for (size_t i = 0; i < count; ++i) peak = std::max(peak, std::abs(samples[i]));
    for (size_t i = 0; i < count; ++i) {
        auto value = static_cast<int16_t>(samples[i] * (0.99f / peak) * 32767.0f);
        output.write(reinterpret_cast<const char*>(&value), 2);
    }
    if (!output) throw std::runtime_error("Cannot write " + path);
}

std::vector<float> infer_audio(Ort::Session& session, Input& input, int64_t voice, int64_t style, float speed) {
    const char* names[] = {"tokens", "stress", "voice", "speed", "pitch_shift", "pitch_range",
                           "style", "style_strength", "style_weights"};
    const char* results[] = {"audio", "durations"};
    auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
    const int64_t row[] = {1, static_cast<int64_t>(input.tokens.size())};
    const int64_t one[] = {1};
    const int64_t weights_shape[] = {1, 13};
    float shift = 0.0f, range = 1.0f, strength = 1.0f, weights[13] = {};
    std::vector<Ort::Value> tensors;
    tensors.push_back(Ort::Value::CreateTensor<int64_t>(memory, input.tokens.data(), input.tokens.size(), row, 2));
    tensors.push_back(Ort::Value::CreateTensor<int64_t>(memory, input.stress.data(), input.stress.size(), row, 2));
    tensors.push_back(Ort::Value::CreateTensor<int64_t>(memory, &voice, 1, one, 1));
    tensors.push_back(Ort::Value::CreateTensor<float>(memory, &speed, 1, one, 1));
    tensors.push_back(Ort::Value::CreateTensor<float>(memory, &shift, 1, one, 1));
    tensors.push_back(Ort::Value::CreateTensor<float>(memory, &range, 1, one, 1));
    tensors.push_back(Ort::Value::CreateTensor<int64_t>(memory, &style, 1, one, 1));
    tensors.push_back(Ort::Value::CreateTensor<float>(memory, &strength, 1, one, 1));
    tensors.push_back(Ort::Value::CreateTensor<float>(memory, weights, 13, weights_shape, 2));
    auto values = session.Run(Ort::RunOptions{nullptr}, names, tensors.data(), tensors.size(), results, 2);
    const float* audio = values[0].GetTensorData<float>();
    const size_t count = values[0].GetTensorTypeAndShapeInfo().GetElementCount();
    float peak = 0;
    for (size_t i = 0; i < count; ++i) {
        if (!std::isfinite(audio[i])) throw std::runtime_error("Nonfinite audio");
        peak = std::max(peak, std::abs(audio[i]));
    }
    if (count == 0 || peak < 0.00001f) throw std::runtime_error("Empty or silent audio");
    return std::vector<float>(audio, audio + count);
}

void run(Ort::Session& session, Input& input, const std::string& output, int trial,
         int64_t voice, int64_t style) {
    const auto start = Clock::now();
    auto audio = infer_audio(session, input, voice, style, 1.0f);
    const double seconds = std::chrono::duration<double>(Clock::now() - start).count();
    const size_t count = audio.size();
    float peak = 0;
    for (float sample : audio) peak = std::max(peak, std::abs(sample));
    double duration = static_cast<double>(count) / 24000.0;
    std::cout << input.name << ',' << trial << ',' << seconds << ',' << duration << ','
              << seconds / duration << ',' << peak << std::endl;
    if (trial == 1) write_wav(output + "/" + input.name + ".wav", audio.data(), count);
}

Ort::SessionOptions session_options(const std::string& backend, int threads) {
    if (threads < 1) throw std::runtime_error("Positive thread count required");
    Ort::SessionOptions options;
    options.SetIntraOpNumThreads(threads).SetInterOpNumThreads(1);
    options.AddConfigEntry("session.intra_op.allow_spinning", "0");
    options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_ENABLE_ALL);
    if (backend == "trt-fp16" || backend == "trt-fp32") {
        OrtTensorRTProviderOptions trt{};
        trt.trt_max_partition_iterations = 100;
        trt.trt_min_subgraph_size = 5;
        trt.trt_max_workspace_size = 256 * 1024 * 1024;
        trt.trt_fp16_enable = backend == "trt-fp16";
        trt.trt_force_sequential_engine_build = 1;
        options.AppendExecutionProvider_TensorRT(trt);
    } else if (backend != "cuda" && backend != "cpu") {
        throw std::runtime_error("Unknown backend " + backend);
    }
    if (backend != "cpu") {
        OrtCUDAProviderOptions cuda;
        cuda.cudnn_conv_algo_search = OrtCudnnConvAlgoSearchHeuristic;
        cuda.gpu_mem_limit = 1200ULL * 1024 * 1024;
        cuda.arena_extend_strategy = 1;
        options.AppendExecutionProvider_CUDA(cuda);
    }
    return options;
}

// The worker protocol uses ASCII tensor headers and little-endian float32 audio.
int serve(const char* model, const std::string& backend, int threads) {
    std::ios::sync_with_stdio(false);
    Ort::Env env(ORT_LOGGING_LEVEL_WARNING, "liltts-worker");
    auto options = session_options(backend, threads);
    Ort::Session session(env, model, options);
    std::cout << "READY\n" << std::flush;
    size_t count;
    int64_t voice, style;
    float speed;
    while (std::cin >> count >> voice >> style >> speed) {
        if (count == 0 || count > 512 || voice < 0 || voice > 1 || style < 0 || style > 12
                || !std::isfinite(speed) || speed < 0.5f || speed > 2.0f) {
            throw std::runtime_error("Invalid synthesis parameters");
        }
        Input input{"", std::vector<int64_t>(count), std::vector<int64_t>(count)};
        for (auto& token : input.tokens) std::cin >> token;
        for (auto& mark : input.stress) std::cin >> mark;
        if (!std::cin) throw std::runtime_error("Truncated input");
        auto audio = infer_audio(session, input, voice, style, speed);
        std::cout << "OK " << audio.size() << '\n';
        std::cout.write(reinterpret_cast<const char*>(audio.data()), audio.size() * sizeof(float));
        std::cout.flush();
        if (!std::cout) break;
    }
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 5 && std::string(argv[1]) == "--serve") {
        try {
            return serve(argv[2], argv[3], std::stoi(argv[4]));
        } catch (const std::exception& error) {
            std::cerr << error.what() << std::endl;
            return 1;
        }
    }
    if (argc != 7 && argc != 8) {
        std::cerr << "Usage: native_probe MODEL INPUTS cpu|cuda|trt-fp32|trt-fp16 THREADS REPEATS OUTPUT [profile]\n";
        return 2;
    }
    try {
        auto inputs = read_inputs(argv[2]);
        std::string backend = argv[3], output = argv[6];
        const int threads = std::stoi(argv[4]), repeats = std::stoi(argv[5]);
        if (threads < 1 || repeats < 1) throw std::runtime_error("Positive threads/repeats required");
        const char* voice_env = std::getenv("LILTTS_VOICE_INDEX");
        const char* style_env = std::getenv("LILTTS_STYLE_INDEX");
        const int64_t voice = voice_env ? std::stoll(voice_env) : 0;
        const int64_t style = style_env ? std::stoll(style_env) : 0;
        if (voice < 0 || voice > 1 || style < 0 || style > 12) throw std::runtime_error("Invalid voice/style index");
        std::cerr << "voice_index=" << voice << " style_index=" << style << std::endl;
        Ort::Env env(ORT_LOGGING_LEVEL_WARNING, "liltts-probe");
        auto options = session_options(backend, threads);
        const bool profiling = argc == 8;
        if (profiling) options.EnableProfiling((output + "/graph").c_str());
        const auto start = Clock::now();
        Ort::Session session(env, argv[1], options);
        std::cerr << "load_seconds=" << std::chrono::duration<double>(Clock::now() - start).count() << std::endl;
        std::cout << std::fixed << std::setprecision(6)
                  << "case,trial,seconds,audio_seconds,rtf,peak\n";
        run(session, inputs.front(), output, 0, voice, style);
        for (auto& input : inputs) {
            for (int trial = 1; trial <= repeats; ++trial) run(session, input, output, trial, voice, style);
        }
        if (profiling) {
            Ort::AllocatorWithDefaultOptions allocator;
            char* path = session.EndProfiling(allocator);
            std::cerr << "profile=" << path << std::endl;
            allocator.Free(path);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << std::endl;
        return 1;
    }
}
