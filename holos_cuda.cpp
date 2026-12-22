#include <onnxruntime_cxx_api.h>

#include <array>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

// Binary float32 inputs in aligned features, f0, energy, source, voice order.
// Each request has a decimal frame count followed by a newline.
int main(int argc, char** argv) {
    if (argc < 3 || argc > 4) {
        std::cerr << "Usage: holos_cuda MODEL cuda|cpu [profile-prefix]\n";
        return 2;
    }
    try {
        std::ios::sync_with_stdio(false);
        Ort::Env env(ORT_LOGGING_LEVEL_WARNING, "holos-window");
        Ort::SessionOptions options;
        options.SetIntraOpNumThreads(3).SetInterOpNumThreads(1);
        options.AddConfigEntry("session.intra_op.allow_spinning", "0");
        options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_ENABLE_ALL);
        const std::string backend = argv[2];
        if (backend == "cuda") {
            OrtCUDAProviderOptions cuda;
            cuda.cudnn_conv_algo_search = OrtCudnnConvAlgoSearchHeuristic;
            cuda.gpu_mem_limit = 1200ULL * 1024 * 1024;
            cuda.arena_extend_strategy = 1;
            options.AppendExecutionProvider_CUDA(cuda);
        } else if (backend != "cpu") {
            throw std::runtime_error("Expected cuda or cpu");
        }
        if (argc == 4) options.EnableProfiling(argv[3]);
        Ort::Session session(env, argv[1], options);
        auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
        const char* names[] = {"index_select", "f0", "energy", "source", "voice"};
        const char* outputs[] = {"audio"};
        std::cout << "READY\n" << std::flush;
        std::string header;
        while (std::getline(std::cin, header)) {
            const int64_t frames = std::stoll(header);
            if (frames < 1 || frames > 80) throw std::runtime_error("Invalid window frame count");
            const std::array<std::vector<int64_t>, 5> shapes{{
                {1, 512, frames}, {1, 2 * frames}, {1, 2 * frames},
                {1, 600 * frames}, {1, 256}
            }};
            std::vector<std::vector<float>> values;
            std::vector<Ort::Value> tensors;
            values.reserve(shapes.size());
            tensors.reserve(shapes.size());
            for (const auto& shape : shapes) {
                size_t count = 1;
                for (auto dim : shape) count *= dim;
                values.emplace_back(count);
                auto& value = values.back();
                std::cin.read(reinterpret_cast<char*>(value.data()), count * sizeof(float));
                if (!std::cin) throw std::runtime_error("Truncated input");
                tensors.push_back(Ort::Value::CreateTensor<float>(
                    memory, value.data(), value.size(), shape.data(), shape.size()));
            }
            auto result = session.Run(Ort::RunOptions{nullptr}, names, tensors.data(),
                                      tensors.size(), outputs, 1);
            const auto count = result[0].GetTensorTypeAndShapeInfo().GetElementCount();
            const float* audio = result[0].GetTensorData<float>();
            if (count != static_cast<size_t>(600 * frames)) throw std::runtime_error("Unexpected sample count");
            for (size_t i = 0; i < count; ++i) {
                if (!std::isfinite(audio[i])) throw std::runtime_error("Nonfinite audio");
            }
            std::cout << "OK " << count << '\n';
            std::cout.write(reinterpret_cast<const char*>(audio), count * sizeof(float));
            std::cout.flush();
        }
        if (argc == 4) {
            Ort::AllocatorWithDefaultOptions allocator;
            char* profile = session.EndProfiling(allocator);
            allocator.Free(profile);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
