#include <iostream>
#include <fstream>
#include <fcntl.h>
#include <unistd.h>
#include <termios.h>
#include <cstring>
#include <ctime>
#include <iomanip>
#include <sstream>
#include <chrono>
#include <vector>
#include <string>
#include <cstdlib>
#include <cerrno>
#include <cmath>
#include <functional>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <nlohmann/json.hpp> // For JSON parsing

using json = nlohmann::json;

const json DEFAULT_SETTINGS = {
    {"sample_rate", 20000}, {"power", "max"}, {"speed_magnitude", 8}, {"range_magnitude", 8},
    {"speed_magnitude_max", 0}, {"range_magnitude_max", 0},
    {"min_speed", 1.0}, {"max_speed", 0.0}, {"min_range", 1.0}, {"max_range", 0.0}, {"direction", "inbound"},
    {"report_delay", 100}
};

bool valid_settings(const json& settings) {
    if (!settings.is_object() || settings.size() != DEFAULT_SETTINGS.size()) return false;
    for (auto it = DEFAULT_SETTINGS.begin(); it != DEFAULT_SETTINGS.end(); ++it) {
        if (!settings.contains(it.key())) return false;
    }
    for (const char* key : {"speed_magnitude", "range_magnitude", "speed_magnitude_max", "range_magnitude_max"}) {
        if (!settings[key].is_number_integer() || settings[key] < 0 || settings[key] > 65) return false;
    }
    for (const auto& limit : {std::make_pair("min_speed", 25), std::make_pair("max_speed", 25),
                              std::make_pair("min_range", 60), std::make_pair("max_range", 60)}) {
        if (!settings[limit.first].is_number()) return false;
        double value = settings[limit.first].get<double>();
        if (!std::isfinite(value) || value < 0 || value > limit.second) return false;
    }
    if (!settings["sample_rate"].is_number_integer() ||
        (settings["sample_rate"] != 1000 && settings["sample_rate"] != 5000 &&
         settings["sample_rate"] != 10000 && settings["sample_rate"] != 20000 &&
         settings["sample_rate"] != 50000 && settings["sample_rate"] != 100000)) return false;
    if (!settings["report_delay"].is_number_integer() ||
        (settings["report_delay"] != 0 && settings["report_delay"] != 1 &&
         settings["report_delay"] != 5 && settings["report_delay"] != 10 &&
         settings["report_delay"] != 50 && settings["report_delay"] != 100 &&
         settings["report_delay"] != 500 && settings["report_delay"] != 1000)) return false;
    for (const auto& pair : {std::make_pair("min_speed", "max_speed"), std::make_pair("min_range", "max_range"),
                             std::make_pair("speed_magnitude", "speed_magnitude_max"),
                             std::make_pair("range_magnitude", "range_magnitude_max")}) {
        double low = settings[pair.first].get<double>();
        double high = settings[pair.second].get<double>();
        if (high != 0 && high < low) return false;
    }
    if (!settings["direction"].is_string() ||
        (settings["direction"] != "inbound" && settings["direction"] != "outbound" &&
         settings["direction"] != "both")) return false;
    if (!settings["power"].is_string() ||
        (settings["power"] != "max" && settings["power"] != "mid" && settings["power"] != "min")) return false;
    return true;
}

bool write_command(int serial_port, const std::string& command) {
    std::string cmd = command + "\n";
    size_t written = 0;
    while (written < cmd.size()) {
        ssize_t n = write(serial_port, cmd.data() + written, cmd.size() - written);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            std::cerr << "Failed to write radar command: " << strerror(errno) << std::endl;
            return false;
        }
        written += static_cast<size_t>(n);
    }
    return true;
}

bool configure_sensor(int serial_port) {
    auto now = std::chrono::system_clock::now();
    auto duration = now.time_since_epoch();
    auto seconds = std::chrono::duration_cast<std::chrono::seconds>(duration).count();

    std::vector<std::string> config_commands = {
        "UM",
        "C=" + std::to_string(seconds),
        "F3",
        "BV",
        "OS",
        "OD",
        "OM",
        "OU",
        "OV",
        "OT",
        "OJ",
        "OY",
        "O1",
        "IR"
    };

    for (const auto& command : config_commands) {
        if (!write_command(serial_port, command)) return false;
        usleep(100000);
    }
    return true;
}


std::string daily_filename(const std::string& kind) {
    std::time_t now = std::time(nullptr);
    std::tm utc;
    gmtime_r(&now, &utc);
    const char* data_dir = std::getenv("CSV_DIR");
    if (!data_dir || !*data_dir) data_dir = "/data/csv";
    std::ostringstream name;
    name << data_dir << "/" << std::put_time(&utc, "%Y-%m-%d") << "_hail_" << kind << ".csv";
    return name.str();
}

bool append_csv(const std::string& filename, const std::string& header, const std::string& row) {
    std::ifstream existing(filename, std::ios::binary | std::ios::ate);
    bool needs_header = !existing.is_open() || existing.tellg() == 0;
    std::ofstream csv_file(filename, std::ios::app);
    if (!csv_file.is_open()) {
        std::cerr << "Failed to open CSV file: " << filename << std::endl;
        return false;
    }
    if (needs_header) csv_file << header << '\n';
    csv_file << row << '\n';
    csv_file.close();
    if (!csv_file) {
        std::cerr << "Failed to write CSV file: " << filename << std::endl;
        return false;
    }
    return true;
}

bool process_message(const std::string& message, json& parsed) {
    std::cout << "Received: " << message << std::endl;
    try {
        parsed = json::parse(message);
        std::string time = parsed.value("time", "");
        std::string unit = parsed.value("unit", "");
        std::string magnitude = parsed.value("magnitude", "");
        std::string speed = parsed.value("speed", "");
        if (time.empty() || unit.empty()) return true;
        if (!magnitude.empty() && !speed.empty()) {
            return append_csv(daily_filename("speed"), "Time,Unit,Magnitude,Speed",
                              time + "," + unit + "," + magnitude + "," + speed);
        }
        if (!parsed.contains("range")) return true;
        const auto& range = parsed.at("range");
        std::vector<std::string> values;
        if (range.is_string()) values.push_back(range.get<std::string>());
        else if (range.is_number()) values.push_back(range.dump());
        else if (range.is_array()) {
            for (const auto& value : range) {
                if (value.is_string()) values.push_back(value.get<std::string>());
                else if (value.is_number()) values.push_back(value.dump());
                else throw std::invalid_argument("range array contains a non-numeric value");
            }
        } else throw std::invalid_argument("range must be a string, number, or array");
        for (const auto& value : values) {
            if (value.empty() || value.find_first_of(",\"\r\n") != std::string::npos) {
                throw std::invalid_argument("invalid range value");
            }
            if (!append_csv(daily_filename("range"), "Time,Unit,Range",
                            time + "," + unit + "," + value)) return false;
        }
    } catch (const json::exception& e) {
        std::cerr << "Invalid radar message: " << e.what() << std::endl;
    } catch (const std::invalid_argument& e) {
        std::cerr << "Invalid radar message: " << e.what() << std::endl;
    }
    return true;
}

class Radar {
public:
    explicit Radar(int fd) : fd_(fd) {}

    bool read_available(const std::function<void(const json&)>& on_message) {
        char data[256];
        ssize_t n = read(fd_, data, sizeof(data));
        if (n < 0 && errno == EINTR) return true;
        if (n <= 0) {
            std::cerr << "Error reading serial port: " << (n < 0 ? strerror(errno) : "end of stream") << std::endl;
            return false;
        }
        buffer_.append(data, static_cast<size_t>(n));
        size_t pos;
        while ((pos = buffer_.find('\n')) != std::string::npos) {
            std::string line = buffer_.substr(0, pos);
            buffer_.erase(0, pos + 1);
            json parsed;
            if (!process_message(line, parsed)) return false;
            if (parsed.is_object()) on_message(parsed);
        }
        if (buffer_.size() > 65536) {
            std::cerr << "Radar message exceeded maximum length" << std::endl;
            return false;
        }
        return true;
    }

    bool send_setting(const std::string& command, const std::string& key, const json& expected) {
        if (!write_command(fd_, command)) return false;
        auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
        bool confirmed = false;
        while (!confirmed && std::chrono::steady_clock::now() < deadline) {
            pollfd descriptor = {fd_, POLLIN, 0};
            int ready = poll(&descriptor, 1, 200);
            if (ready < 0 && errno == EINTR) continue;
            if (ready < 0 || (descriptor.revents & (POLLERR | POLLHUP | POLLNVAL))) break;
            if (ready && !read_available([&](const json& message) {
                if (!message.contains(key)) return;
                const json& actual = message.at(key);
                if (expected.is_number()) {
                    try {
                        double actual_number = actual.is_number() ? actual.get<double>() :
                            std::stod(actual.get<std::string>());
                        confirmed = std::abs(actual_number - expected.get<double>()) < 0.001;
                    } catch (const std::exception&) {
                        confirmed = false;
                    }
                } else {
                    confirmed = actual == expected;
                }
            })) return false;
        }
        if (!confirmed) std::cerr << "Radar did not confirm " << command << std::endl;
        return confirmed;
    }

    bool apply(const json& settings) {
        const int sample = settings["sample_rate"];
        const int delay = settings["report_delay"];
        const std::string direction = settings["direction"];
        const std::string power = settings["power"];
        std::string direction_command = direction == "inbound" ? "R+" : direction == "outbound" ? "R-" : "R|";
        std::string direction_response = direction == "inbound" ? "Towards Only" :
                                         direction == "outbound" ? "Away Only" : "Either";
        const std::string sample_command = sample == 1000 ? "SI" : sample == 5000 ? "SV" :
            sample == 10000 ? "S1" : sample == 20000 ? "S2" : sample == 50000 ? "SL" : "SC";
        const std::string delay_command = delay == 0 ? "W0" : delay == 1 ? "WI" : delay == 5 ? "WV" :
            delay == 10 ? "WX" : delay == 50 ? "WL" : delay == 100 ? "WC" : delay == 500 ? "WD" : "WM";
        const std::string power_command = power == "max" ? "PX" : power == "mid" ? "P3" : "P7";
        return send_setting(sample_command, "DopplerSampleRateHz", sample) &&
               (power == "max" ? send_setting(power_command, "Power", "Max") :
                send_setting(power_command, "PowerReduction", power == "mid" ? 3 : 7)) &&
               send_setting("M<0", "SpeedMagnitudeMax", "No Maximum Speed Magnitude") &&
               send_setting("M>" + settings["speed_magnitude"].dump(), "SpeedMagnitudeMin", settings["speed_magnitude"]) &&
               (settings["speed_magnitude_max"] == 0 ||
                send_setting("M<" + settings["speed_magnitude_max"].dump(), "SpeedMagnitudeMax", settings["speed_magnitude_max"])) &&
               send_setting("m<0", "RangeMagnitudeMax", "No Maximum Range Magnitude") &&
               send_setting("m>" + settings["range_magnitude"].dump(), "RangeMagnitudeMin", settings["range_magnitude"]) &&
               (settings["range_magnitude_max"] == 0 ||
                send_setting("m<" + settings["range_magnitude_max"].dump(), "RangeMagnitudeMax", settings["range_magnitude_max"])) &&
               send_setting(delay_command, "WaitTime", delay) &&
               send_setting("R<0", "RequiredMaxSpeed", "No Maximum Speed") &&
               send_setting("R>" + (settings["min_speed"].get<double>() == 0 ? std::string("0") : settings["min_speed"].dump()),
                            "RequiredMinSpeed", settings["min_speed"]) &&
               (settings["max_speed"].get<double>() == 0 ||
                send_setting("R<" + settings["max_speed"].dump(), "RequiredMaxSpeed", settings["max_speed"])) &&
               send_setting("r<0", "RequiredMaxRange", "No Maximum Range") &&
               send_setting("r>" + (settings["min_range"].get<double>() == 0 ? std::string("0") : settings["min_range"].dump()),
                            "RequiredMinRange", settings["min_range"]) &&
               (settings["max_range"].get<double>() == 0 ||
                send_setting("r<" + settings["max_range"].dump(), "RequiredMaxRange", settings["max_range"])) &&
               send_setting(direction_command, "RequiredDirection", direction_response);
    }

private:
    int fd_;
    std::string buffer_;
};

bool save_settings(const std::string& path, const json& settings) {
    const std::string temporary = path + ".tmp";
    std::ofstream file(temporary, std::ios::trunc);
    if (!file) {
        std::cerr << "Cannot write settings: " << strerror(errno) << std::endl;
        return false;
    }
    file << settings.dump(2) << '\n';
    file.close();
    if (!file || std::rename(temporary.c_str(), path.c_str()) != 0) {
        std::cerr << "Cannot save settings: " << strerror(errno) << std::endl;
        return false;
    }
    return true;
}

int make_control_socket(const std::string& path) {
    if (path.size() >= sizeof(sockaddr_un::sun_path)) {
        std::cerr << "Control socket path too long" << std::endl;
        return -1;
    }
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    sockaddr_un address = {};
    address.sun_family = AF_UNIX;
    std::strncpy(address.sun_path, path.c_str(), sizeof(address.sun_path) - 1);
    unlink(path.c_str());
    if (bind(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) < 0 || listen(fd, 4) < 0) {
        std::cerr << "Cannot create control socket: " << strerror(errno) << std::endl;
        close(fd);
        return -1;
    }
    return fd;
}

bool handle_control(int server, Radar& radar, json& current, const std::string& config_path) {
    int client = accept(server, nullptr, nullptr);
    if (client < 0) {
        std::cerr << "Control connection failed: " << strerror(errno) << std::endl;
        return true;
    }
    timeval timeout = {2, 0};
    setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    std::string input;
    char chunk[1024];
    while (input.size() <= 8192 && input.find('\n') == std::string::npos) {
        ssize_t n = recv(client, chunk, sizeof(chunk), 0);
        if (n <= 0) break;
        input.append(chunk, static_cast<size_t>(n));
    }
    json reply;
    bool healthy = true;
    try {
        if (input.size() > 8192 || input.find('\n') == std::string::npos)
            throw std::invalid_argument("invalid request");
        json request = json::parse(input.substr(0, input.find('\n')));
        const std::string action = request.value("action", "");
        if (action == "get") {
            reply = {{"ok", true}, {"settings", current}, {"defaults", DEFAULT_SETTINGS}};
        } else if (action == "apply" || action == "reset") {
            const json proposed = action == "reset" ? DEFAULT_SETTINGS : request.at("settings");
            if (!valid_settings(proposed)) throw std::invalid_argument("invalid settings");
            if (proposed == current && action != "reset") {
                reply = {{"ok", true}, {"settings", current}};
            } else if (!radar.apply(proposed) || !save_settings(config_path, proposed)) {
                std::cerr << "Settings failed; restoring previous settings" << std::endl;
                healthy = radar.apply(current);
                reply = {{"ok", false}, {"error", healthy ? "Radar did not confirm settings; previous settings restored"
                                                           : "Radar did not confirm settings or rollback; logger restarting"}};
            } else {
                current = proposed;
                reply = {{"ok", true}, {"settings", current}};
            }
        } else throw std::invalid_argument("unknown action");
    } catch (const json::exception& e) {
        reply = {{"ok", false}, {"error", std::string("Invalid request: ") + e.what()}};
    } catch (const std::invalid_argument& e) {
        reply = {{"ok", false}, {"error", e.what()}};
    }
    std::string output = reply.dump() + '\n';
    if (send(client, output.data(), output.size(), MSG_NOSIGNAL) < 0)
        std::cerr << "Cannot send control response: " << strerror(errno) << std::endl;
    close(client);
    return healthy;
}

int main() {
    while (std::time(nullptr) < 1577836800) {
        std::cerr << "Waiting for a plausible system clock before setting radar time" << std::endl;
        sleep(5);
    }
    const char* control_dir = std::getenv("CONTROL_DIR");
    if (!control_dir || !*control_dir) control_dir = "/data/control";
    const std::string config_path = std::string(control_dir) + "/settings.json";
    const std::string socket_path = std::string(control_dir) + "/radar.sock";
    json current = DEFAULT_SETTINGS;
    bool migrate_settings = false;
    std::ifstream config(config_path);
    if (config.is_open()) {
        try {
            config >> current;
            if (current.is_object()) {
                for (const char* key : {"power", "speed_magnitude_max", "range_magnitude_max", "max_speed", "max_range"}) {
                    if (!current.contains(key)) {
                        current[key] = DEFAULT_SETTINGS[key];
                        migrate_settings = true;
                        std::cerr << "Adding default setting: " << key << std::endl;
                    }
                }
            }
            if (!valid_settings(current)) throw std::invalid_argument("invalid saved settings");
        } catch (const std::exception& e) {
            std::cerr << "Cannot load radar settings: " << e.what() << std::endl;
            return 1;
        }
    } else if (errno != ENOENT) {
        std::cerr << "Cannot open radar settings: " << strerror(errno) << std::endl;
        return 1;
    }

    const char* port = std::getenv("SERIAL_PORT");
    if (!port || !*port) port = "/dev/serial0";
    int serial_port = open(port, O_RDWR | O_NOCTTY | O_SYNC);

    if (serial_port == -1) {
        std::cerr << "Failed to open serial port " << port << ": " << strerror(errno) << std::endl;
        return 1;
    }

    termios tty;
    memset(&tty, 0, sizeof tty);

    if (tcgetattr(serial_port, &tty) != 0) {
        std::cerr << "Error from tcgetattr: " << strerror(errno) << std::endl;
        close(serial_port);
        return 1;
    }

    cfsetospeed(&tty, B19200);
    cfsetispeed(&tty, B19200);

    tty.c_cflag &= ~PARENB;
    tty.c_cflag &= ~CSTOPB;
    tty.c_cflag &= ~CSIZE;
    tty.c_cflag |= CS8;

    tty.c_cflag &= ~CRTSCTS;

    tty.c_lflag &= ~(ICANON | ECHO | ECHOE | ISIG);
    tty.c_iflag &= ~(IXON | IXOFF | IXANY);
    tty.c_iflag &= ~(INLCR | ICRNL);
    tty.c_oflag &= ~OPOST;

    tty.c_cc[VMIN] = 1;
    tty.c_cc[VTIME] = 10;

    if (tcsetattr(serial_port, TCSANOW, &tty) != 0) {
        std::cerr << "Error from tcsetattr: " << strerror(errno) << std::endl;
        close(serial_port);
        return 1;
    }

    if (!configure_sensor(serial_port)) {
        close(serial_port);
        return 1;
    }
    Radar radar(serial_port);
    if (!radar.apply(current)) {
        std::cerr << "Failed to confirm saved radar settings" << std::endl;
        close(serial_port);
        return 1;
    }
    if (migrate_settings && !save_settings(config_path, current)) {
        close(serial_port);
        return 1;
    }
    int control = make_control_socket(socket_path);
    if (control < 0) {
        std::cerr << "Failed to start radar control socket: " << strerror(errno) << std::endl;
        close(serial_port);
        return 1;
    }
    bool failed = false;
    while (true) {
        pollfd descriptors[2] = {{serial_port, POLLIN, 0}, {control, POLLIN, 0}};
        int ready = poll(descriptors, 2, -1);
        if (ready < 0 && errno == EINTR) continue;
        if (ready < 0 || (descriptors[0].revents & (POLLERR | POLLHUP | POLLNVAL)) ||
            (descriptors[1].revents & (POLLERR | POLLHUP | POLLNVAL))) {
            std::cerr << "Radar or control socket error" << std::endl;
            failed = true;
            break;
        }
        if ((descriptors[0].revents & POLLIN) &&
            !radar.read_available([](const json&) {})) { failed = true; break; }
        if ((descriptors[1].revents & POLLIN) &&
            !handle_control(control, radar, current, config_path)) { failed = true; break; }
    }
    close(control);
    unlink(socket_path.c_str());
    close(serial_port);
    return failed ? 1 : 0;
}
