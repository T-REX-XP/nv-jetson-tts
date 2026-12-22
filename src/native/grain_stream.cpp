#include "engine.hpp"
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string>

// Headless worker using TalkToMe's resident GrainSpeech engine and PCM callback.
// Input: voice<TAB>UTF-8 sentence. Output: AUDIO count + raw int16 PCM; DONE or ERROR.
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    ttm::Engine engine;
    std::string voice;
    std::cout << "READY\n" << std::flush;
    for (std::string line; std::getline(std::cin, line);) {
        try {
            const auto separator = line.find('\t');
            if (separator == std::string::npos) throw std::runtime_error("Invalid synthesis request");
            const auto key = line.substr(0, separator);
            if (!engine.ready() || voice != key) {
                engine.load(ttm::voice(key), argv[1]);
                voice = key;
            }
            engine.synthesize(line.substr(separator + 1), [](const int16_t *samples, size_t count) {
                if (!count) return;
                std::cout << "AUDIO " << count << '\n';
                std::cout.write(reinterpret_cast<const char *>(samples), count * sizeof(int16_t));
                std::cout.flush();
                if (!std::cout) throw std::runtime_error("PCM output closed");
            });
            if (!engine.dropped_words().empty()) throw std::runtime_error("GrainSpeech could not pronounce all words");
            std::cout << "DONE\n" << std::flush;
        } catch (const std::exception &error) {
            std::string message = error.what();
            std::replace(message.begin(), message.end(), '\n', ' ');
            std::cout << "ERROR " << message << '\n' << std::flush;
        }
    }
}
