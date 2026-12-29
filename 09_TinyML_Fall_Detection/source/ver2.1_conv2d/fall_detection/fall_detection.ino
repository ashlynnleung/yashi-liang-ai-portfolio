#include <Arduino.h>
#include "TensorFlowLite.h"
#include "tensorflow/lite/micro/kernels/micro_ops.h"
#include "tensorflow/lite/micro/micro_error_reporter.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/version.h"
#include "fall_detect_model.h"
#include <Arduino_LSM9DS1.h>
#include <ArduinoBLE.h>
#include <math.h>

// ============================================================================
// TFLite Micro Configuration
// ============================================================================
constexpr int kTensorArenaSize = 80 * 1024;
uint8_t tensor_arena[kTensorArenaSize];

namespace {
    tflite::ErrorReporter* error_reporter = nullptr;
    const tflite::Model* model = nullptr;
    tflite::MicroInterpreter* interpreter = nullptr;
    TfLiteTensor* model_input = nullptr;
    TfLiteTensor* model_output = nullptr;
}

// ============================================================================
// BLE Configuration
// ============================================================================
BLEService fallService("19B10000-E8F2-537E-4F6C-D104768A1214");

BLEStringCharacteristic fallCharacteristic(
    "19B10001-E8F2-537E-4F6C-D104768A1214",
    BLERead | BLENotify,
    32
);

// ============================================================================
// IMU Configuration
// ============================================================================
#define WINDOW_SIZE     100
#define STRIDE          50
#define NUM_CHANNELS    6
#define SAMPLE_RATE_HZ  100

// EMA parameters
#define EMA_ALPHA       0.85f
#define INFERENCE_INTERVAL_MS 2000

// Motion detection
#define MOTION_THRESHOLD    0.15f
#define RESET_AFTER_MS      2000

// Fixed normalization parameters (from calibration)
// Update these values based on your calibration output
#define FIXED_MEAN_ACC_X    -0.028f
#define FIXED_MEAN_ACC_Y    -0.087f
#define FIXED_MEAN_ACC_Z    0.964f
#define FIXED_MEAN_GYRO_X   0.0f
#define FIXED_MEAN_GYRO_Y   0.0f
#define FIXED_MEAN_GYRO_Z   0.0f

#define FIXED_STD_ACC       0.179f   // sqrt(0.032) = 0.179
#define FIXED_STD_GYRO      1.0f

// EMA state
float ema_mean[NUM_CHANNELS];
bool ema_initialized = false;
unsigned long last_reset_time = 0;
bool stationary = false;

const int NUM_CLASSES = 11;

#define VOTE_WINDOW 8

float smooth_conf = 0.0f;
#define ALPHA 0.3f

bool fall_state = false;
#define TH_HIGH 0.35f
#define TH_LOW  0.25f

float vote_buffer[VOTE_WINDOW][NUM_CLASSES];
int vote_idx = 0;
bool vote_filled = false;

float imu_buffer[WINDOW_SIZE][NUM_CHANNELS];
int buffer_write_idx = 0;
bool buffer_full = false;
bool alarm_triggered = false;
bool ble_ok = false;

#define FALL_THRESHOLD_COUNT  3
int fall_detection_counter = 0;
unsigned long last_inference_time = 0;
float last_confidence = 0.0f;

#define LED_RED       22
#define LED_GREEN     23
#define LED_BLUE      24

const char* class_labels[] = {
    "bending",
    "fall_backward",
    "fall_forward",
    "fall_left",
    "fall_right",
    "sitting_down",
    "sitting_still",
    "squatting",
    "standing_still",
    "standing_up",
    "walking"
};

// Debug counters
int debug_print_counter = 0;
#define DEBUG_PRINT_INTERVAL 20

// ============================================================================
// Fixed Normalization Functions
// ============================================================================
float getFixedMean(int channel) {
    switch(channel) {
        case 0: return FIXED_MEAN_ACC_X;
        case 1: return FIXED_MEAN_ACC_Y;
        case 2: return FIXED_MEAN_ACC_Z;
        case 3: return FIXED_MEAN_GYRO_X;
        case 4: return FIXED_MEAN_GYRO_Y;
        case 5: return FIXED_MEAN_GYRO_Z;
        default: return 0.0f;
    }
}

float getFixedStd(int channel) {
    return (channel < 3) ? FIXED_STD_ACC : FIXED_STD_GYRO;
}

float getNormalized(float value, int channel) {
    float mean = getFixedMean(channel);
    float std = getFixedStd(channel);
    return (value - mean) / std;
}

// ============================================================================
// Calibration Function (for display only, no EMA variance)
// ============================================================================
void calibrate() {
    Serial.println("");
    Serial.println("========================================");
    Serial.println("📊 CALIBRATION MODE");
    Serial.println("Keep the device STILL for 2 seconds...");
    Serial.println("========================================");
    
    for (int i = 0; i < 5; i++) {
        digitalWrite(LED_BUILTIN, HIGH);
        delay(200);
        digitalWrite(LED_BUILTIN, LOW);
        delay(200);
    }
    
    int samples = 0;
    float sum[3] = {0};
    float sum_sq[3] = {0};
    
    unsigned long start = millis();
    while (millis() - start < 2000) {
        if (IMU.accelerationAvailable()) {
            float ax, ay, az;
            IMU.readAcceleration(ax, ay, az);
            
            sum[0] += ax; sum[1] += ay; sum[2] += az;
            sum_sq[0] += ax*ax; sum_sq[1] += ay*ay; sum_sq[2] += az*az;
            
            samples++;
        }
        delay(5);
    }
    
    Serial.println("✅ Calibration complete!");
    Serial.print("   Mean (acc): ");
    for (int ch = 0; ch < 3; ch++) {
        float mean = sum[ch] / samples;
        Serial.print(mean, 3);
        Serial.print(" ");
    }
    Serial.println();
    
    Serial.print("   Std (acc): ");
    for (int ch = 0; ch < 3; ch++) {
        float mean = sum[ch] / samples;
        float var = (sum_sq[ch] / samples) - (mean * mean);
        float std = sqrtf(max(var, 0.0001f));
        Serial.print(std, 4);
        Serial.print(" ");
    }
    Serial.println();
    Serial.println("========================================");
    Serial.println("Copy these values to FIXED_MEAN and FIXED_STD");
    Serial.println("========================================");
    
    digitalWrite(LED_BUILTIN, HIGH);
    delay(500);
    digitalWrite(LED_BUILTIN, LOW);
}

// ============================================================================
// EMA Functions (mean only, fixed variance)
// ============================================================================
void initEMA() {
    // Initialize EMA mean with fixed values
    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        ema_mean[ch] = getFixedMean(ch);
    }
    ema_initialized = true;
    stationary = true;
    last_reset_time = millis();
    Serial.println("📊 EMA initialized with fixed means");
}

void updateEMA(float sample[NUM_CHANNELS]) {
    if (!ema_initialized) return;
    
    float energy = 0;
    for (int ch = 0; ch < 3; ch++) {
        energy += fabs(sample[ch]);
    }
    
    if (energy < MOTION_THRESHOLD && !stationary) {
        if (millis() - last_reset_time > RESET_AFTER_MS) {
            stationary = true;
            Serial.println("🟢 Stationary detected");
        }
    } 
    else if (energy > MOTION_THRESHOLD && stationary) {
        stationary = false;
        last_reset_time = millis();
        
        // Reset EMA mean to current sample
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            ema_mean[ch] = sample[ch];
        }
        Serial.println("🔄 EMA reset - new action started");
        Serial.print("   New mean (acc): ");
        for (int ch = 0; ch < 3; ch++) {
            Serial.print(ema_mean[ch], 3);
            Serial.print(" ");
        }
        Serial.println();
        return;
    }
    
    // Update EMA mean during motion
    if (!stationary) {
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            ema_mean[ch] = EMA_ALPHA * ema_mean[ch] + (1 - EMA_ALPHA) * sample[ch];
        }
    }
}

void printEMAStatus() {
    Serial.print("📊 EMA | stationary: ");
    Serial.print(stationary ? "YES" : "NO");
    Serial.print(" | mean(acc): ");
    for (int ch = 0; ch < 3; ch++) {
        Serial.print(ema_mean[ch], 3);
        Serial.print(" ");
    }
    Serial.println();
}

// ============================================================================
// Helper Functions
// ============================================================================
void setLEDColor(int r, int g, int b) {
    analogWrite(LED_RED, 255 - r);
    analogWrite(LED_GREEN, 255 - g);
    analogWrite(LED_BLUE, 255 - b);
}

void indicateNormal() { setLEDColor(0, 255, 0); }
void indicateWarning() { setLEDColor(255, 255, 0); }
void indicateFallDetected() {
    for (int i = 0; i < 3; i++) {
        setLEDColor(255, 0, 0);
        delay(100);
        setLEDColor(0, 0, 0);
        delay(100);
    }
    setLEDColor(255, 0, 0);
}

void readIMUAndUpdateBuffer() {
    if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
        float ax, ay, az, gx, gy, gz;
        IMU.readAcceleration(ax, ay, az);
        IMU.readGyroscope(gx, gy, gz);

        static int debug_counter = 0;
        debug_counter++;
        if (debug_counter >= 50) {
            debug_counter = 0;
            float norm_ax = getNormalized(ax, 0);
            float norm_ay = getNormalized(ay, 1);
            float norm_az = getNormalized(az, 2);
            float norm_gx = getNormalized(gx, 3);
            float norm_gy = getNormalized(gy, 4);
            float norm_gz = getNormalized(gz, 5);

            Serial.print("norm: ");
            Serial.print(norm_ax, 1); Serial.print(" ");
            Serial.print(norm_ay, 1); Serial.print(" ");
            Serial.print(norm_az, 1); Serial.print(" ");
            Serial.print(norm_gx, 1); Serial.print(" ");
            Serial.print(norm_gy, 1); Serial.print(" ");
            Serial.println(norm_gz, 1);
        }

        float sample[NUM_CHANNELS] = {ax, ay, az, gx, gy, gz};
        updateEMA(sample);
        
        imu_buffer[buffer_write_idx][0] = ax;
        imu_buffer[buffer_write_idx][1] = ay;
        imu_buffer[buffer_write_idx][2] = az;
        imu_buffer[buffer_write_idx][3] = gx;
        imu_buffer[buffer_write_idx][4] = gy;
        imu_buffer[buffer_write_idx][5] = gz;
        
        buffer_write_idx++;
        if (buffer_write_idx >= WINDOW_SIZE) {
            buffer_write_idx = 0;
            buffer_full = true;
        }
    }
}

bool isFallClass(int class_id) {
    if (class_id < 0) return false;
    const char* label = class_labels[class_id];
    for (int i = 0; label[i] != '\0'; i++) {
        if (label[i] == 'f' && label[i+1] == 'a' && label[i+2] == 'l' && label[i+3] == 'l') {
            return true;
        }
    }
    return false;
}

void sendAlert(int class_id) {
    Serial.println("");
    Serial.println("========================================");
    Serial.print("⚠️ FALL DETECTED! Activity: ");
    Serial.println(class_labels[class_id]);
    Serial.println("========================================");
}

int runInference() {
    if (!buffer_full || !ema_initialized) return -1;
    
    int start_idx = buffer_write_idx;
    
    float input_scale = model_input->params.scale;
    int input_zp = model_input->params.zero_point;
    int8_t* input_data = model_input->data.int8;
    
    for (int i = 0; i < WINDOW_SIZE; i++) {
        int idx = (start_idx + i) % WINDOW_SIZE;

        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            float normalized = getNormalized(imu_buffer[idx][ch], ch);
            int quantized = (int)(normalized / input_scale + input_zp);

            if (quantized > 127) quantized = 127;
            if (quantized < -128) quantized = -128;

            int flat_index = (i * 1 * NUM_CHANNELS) + (0 * NUM_CHANNELS) + ch;
            input_data[flat_index] = (int8_t)quantized;
        }
    }
    
    if (interpreter->Invoke() != kTfLiteOk) return -1;
    
    float output_scale = model_output->params.scale;
    int output_zp = model_output->params.zero_point;
    int8_t* output_data = model_output->data.int8;
    
    float max_prob = -1;
    int pred_class = -1;

    for (int i = 0; i < NUM_CLASSES; i++) {
        float prob = (output_data[i] - output_zp) * output_scale;
        vote_buffer[vote_idx][i] = prob;
    }

    vote_idx++;
    if (vote_idx >= VOTE_WINDOW) {
        vote_idx = 0;
        vote_filled = true;
    }

    if (!vote_filled) {
        for (int i = 0; i < NUM_CLASSES; i++) {
            float prob = vote_buffer[(vote_idx - 1 + VOTE_WINDOW) % VOTE_WINDOW][i];
            if (prob > max_prob) {
                max_prob = prob;
                pred_class = i;
            }
        }
        last_confidence = max_prob;
        return pred_class;
    }

    float avg[NUM_CLASSES] = {0};
    int valid_frames = VOTE_WINDOW;

    for (int c = 0; c < NUM_CLASSES; c++) {
        for (int t = 0; t < valid_frames; t++) {
            int idx = (vote_idx + VOTE_WINDOW - 1 - t) % VOTE_WINDOW;
            avg[c] += vote_buffer[idx][c];
        }
        avg[c] /= valid_frames;
    }

    for (int i = 0; i < NUM_CLASSES; i++) {
        if (avg[i] > max_prob) {
            max_prob = avg[i];
            pred_class = i;
        }
    }
    float new_conf = max_prob;
    smooth_conf = ALPHA * new_conf + (1 - ALPHA) * smooth_conf;
    last_confidence = max_prob;
    return pred_class;
}

float getWindowEnergy() {
    if (!buffer_full) return 0;
    
    float energy = 0;
    for (int i = 0; i < WINDOW_SIZE; i++) {
        energy += fabs(imu_buffer[i][0]) + fabs(imu_buffer[i][1]) + fabs(imu_buffer[i][2]);
    }
    return energy / WINDOW_SIZE;
}

// ============================================================================
// Setup
// ============================================================================
void setup() {
    Serial.begin(115200);
    delay(2000);
    
    Serial.println("========================================");
    Serial.println("Fall Detection System - Fixed Normalization");
    Serial.println("========================================");
    
    if (!IMU.begin()) {
        Serial.println("IMU failed!");
        while (1);
    }
    Serial.println("IMU initialized");
    
    pinMode(LED_BUILTIN, OUTPUT);
    pinMode(LED_RED, OUTPUT);
    pinMode(LED_GREEN, OUTPUT);
    pinMode(LED_BLUE, OUTPUT);
    setLEDColor(0, 255, 0);
    
    for (int i = 0; i < VOTE_WINDOW; i++) {
        for (int j = 0; j < NUM_CLASSES; j++) {
            vote_buffer[i][j] = 0.0f;
        }
    }

    // Load model
    static tflite::MicroErrorReporter micro_error_reporter;
    error_reporter = &micro_error_reporter;
    
    model = tflite::GetModel(fall_detect_model);
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        error_reporter->Report("Model version mismatch");
        while (1);
    }
    
    static tflite::MicroMutableOpResolver<12> micro_resolver(error_reporter);
    micro_resolver.AddConv2D();
    micro_resolver.AddDepthwiseConv2D();
    micro_resolver.AddFullyConnected();
    micro_resolver.AddReshape();
    micro_resolver.AddSoftmax();
    micro_resolver.AddQuantize();
    micro_resolver.AddDequantize();
    micro_resolver.AddMaxPool2D();
    micro_resolver.AddMean();
    micro_resolver.AddAveragePool2D();
    micro_resolver.AddMul();   
    micro_resolver.AddAdd();   
    
    static tflite::MicroInterpreter static_interpreter(
        model, micro_resolver, tensor_arena, kTensorArenaSize, error_reporter);
    interpreter = &static_interpreter;
    
    if (interpreter->AllocateTensors() != kTfLiteOk) {
        error_reporter->Report("AllocateTensors failed");
        while (1);
    }
    
    model_input = interpreter->input(0);
    model_output = interpreter->output(0);
    
    // Calibrate and get values (optional, for display)
    calibrate();
    
    // Initialize EMA with fixed means
    initEMA();
    
    Serial.println("System Ready!");
    Serial.println("🟢 Green: Normal | 🟡 Yellow: Warning | 🔴 Red: FALL");
    Serial.println("");

    ble_ok = BLE.begin();
    if (!ble_ok) {
        Serial.println("BLE failed! Continue without BLE.");
    } else {
        BLE.setLocalName("FallDetector");
        BLE.setAdvertisedService(fallService);
        fallService.addCharacteristic(fallCharacteristic);
        BLE.addService(fallService);
        fallCharacteristic.writeValue("System Ready");
        BLE.advertise();
        Serial.println("BLE advertising...");
    }
}

// ============================================================================
// Loop
// ============================================================================
void loop() {
    if (ble_ok) {
        BLE.poll();
    }

    if (alarm_triggered) {
        if (ble_ok) {
            static unsigned long last_notify = 0;
            if (millis() - last_notify > 1000) {
                last_notify = millis();
                fallCharacteristic.writeValue("FALL DETECTED");
            }
        }
        delay(10);
        return;
    }
    
    unsigned long current_time = millis();
    readIMUAndUpdateBuffer();
    
    if (current_time - last_inference_time >= INFERENCE_INTERVAL_MS) {
        last_inference_time = current_time;
        
        int prediction = runInference();
        
        debug_print_counter++;
        if (debug_print_counter >= DEBUG_PRINT_INTERVAL) {
            debug_print_counter = 0;
            printEMAStatus();
        }
        
        if (prediction >= 0) {
            Serial.print("→ ");
            Serial.print(class_labels[prediction]);
            Serial.print(" [");
            Serial.print(last_confidence, 2);
            Serial.print("]");
            
            if (stationary) {
                Serial.print(" 🟢");
            }

            bool is_fall = isFallClass(prediction);
            float window_energy = getWindowEnergy();
            bool is_moving = (window_energy > 0.3f);
            
            static int energy_dbg = 0;
            if (energy_dbg++ >= 10) {
                energy_dbg = 0;
                Serial.print(" [E:");
                Serial.print(window_energy, 2);
                Serial.print("]");
            }

            if (!fall_state) {
                if (is_fall && smooth_conf > TH_HIGH && is_moving) {
                    fall_state = true;
                    fall_detection_counter++;
                    Serial.print(" | FALL[");
                    Serial.print(fall_detection_counter);
                    Serial.print("/");
                    Serial.print(FALL_THRESHOLD_COUNT);
                    Serial.print("]");
                }
            } else {
                if (is_fall && smooth_conf > TH_LOW) {
                    fall_detection_counter++;
                    Serial.print(" | FALL[");
                    Serial.print(fall_detection_counter);
                    Serial.print("/");
                    Serial.print(FALL_THRESHOLD_COUNT);
                    Serial.print("]");
                } else {
                    fall_state = false;
                    fall_detection_counter = 0;
                    Serial.print(" | EXIT");
                }
            }

            if (fall_detection_counter >= FALL_THRESHOLD_COUNT && !alarm_triggered) {
                alarm_triggered = true;
                if (ble_ok) {
                    fallCharacteristic.writeValue("FALL DETECTED");
                }
                sendAlert(prediction);
                indicateFallDetected();
                Serial.print(" 🚨 ALARM!");
            } else {
                if (!fall_state) {
                    indicateNormal();
                } else {
                    indicateWarning();
                }
            }
            
            Serial.println();
        }  

        digitalWrite(LED_BUILTIN, HIGH);
        delay(10);
        digitalWrite(LED_BUILTIN, LOW);
    }
}