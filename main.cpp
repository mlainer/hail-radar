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
#include <nlohmann/json.hpp> // For JSON parsing

bool configure_sensor(int serial_port) {
    auto now = std::chrono::system_clock::now();
    auto duration = now.time_since_epoch();
    auto seconds = std::chrono::duration_cast<std::chrono::seconds>(duration).count();

    std::vector<std::string> config_commands = {
        "UM",
        "C=" + std::to_string(seconds),
        "S2",
        "PX",
        "M>8\n",
        "m>8\n",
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
        "WC",
        "R>1",
        "r>1",
        "R+",
        "IR",
        "A!"
    };

    for (const auto& command : config_commands) {
        std::string cmd = command + "\n";
        size_t written = 0;
        while (written < cmd.size()) {
            ssize_t n = write(serial_port, cmd.data() + written, cmd.size() - written);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) {
                std::cerr << "Failed to configure radar: " << strerror(errno) << std::endl;
                return false;
            }
            written += static_cast<size_t>(n);
        }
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

int main() {
    while (std::time(nullptr) < 1577836800) {
        std::cerr << "Waiting for a plausible system clock before setting radar time" << std::endl;
        sleep(5);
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

    std::string buffer;
    char buf[256];
    bool failed = false;
    while (true) {
        int n = read(serial_port, &buf, sizeof(buf) - 1);
        if (n > 0) {
            buf[n] = '\0';
            buffer.append(buf, n);

            size_t pos = 0;
            while ((pos = buffer.find('\n')) != std::string::npos) {
                std::string message = buffer.substr(0, pos);
                std::cout << "Received: " << message << std::endl;

                try {
                    auto json_message = nlohmann::json::parse(message);
                    std::string time = json_message.value("time", "");
                    std::string unit = json_message.value("unit", "");
                    std::string magnitude = json_message.value("magnitude", "");
                    std::string speed = json_message.value("speed", "");
                    if (!time.empty() && !unit.empty()) {
                        if (!magnitude.empty() && !speed.empty()) {
                            if (!append_csv(daily_filename("speed"), "Time,Unit,Magnitude,Speed",
                                            time + "," + unit + "," + magnitude + "," + speed)) {
                                failed = true;
                                break;
                            }
                        } else if (json_message.contains("range")) {
                            const auto& range = json_message.at("range");
                            std::vector<std::string> values;
                            if (range.is_string()) {
                                values.push_back(range.get<std::string>());
                            } else if (range.is_array()) {
                                for (const auto& value : range) {
                                    if (value.is_string()) values.push_back(value.get<std::string>());
                                    else if (value.is_number()) values.push_back(value.dump());
                                    else throw std::invalid_argument("range array contains a non-numeric value");
                                }
                            } else if (range.is_number()) {
                                values.push_back(range.dump());
                            } else {
                                throw std::invalid_argument("range must be a string, number, or array");
                            }
                            for (const auto& value : values) {
                                if (value.empty() || value.find_first_of(",\"\r\n") != std::string::npos) {
                                    throw std::invalid_argument("invalid range value");
                                }
                                if (!append_csv(daily_filename("range"), "Time,Unit,Range",
                                                time + "," + unit + "," + value)) {
                                    failed = true;
                                    break;
                                }
                            }
                            if (failed) break;
                        }
                    }
                } catch (const nlohmann::json::exception& e) {
                    std::cerr << "Invalid radar message: " << e.what() << std::endl;
                } catch (const std::invalid_argument& e) {
                    std::cerr << "Invalid radar message: " << e.what() << std::endl;
                }

                buffer.erase(0, pos + 1);
            }
            if (failed) break;
        } else if (n < 0 && errno != EINTR) {
            std::cerr << "Error reading from serial port: " << strerror(errno) << std::endl;
            failed = true;
            break;
        }
    }

    close(serial_port);
    return failed ? 1 : 0;
}
