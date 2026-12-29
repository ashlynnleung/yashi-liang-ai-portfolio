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
    BLERead | BLENotify, 32);

// ============================================================================
// IMU Configuration
// ============================================================================
#define WINDOW_SIZE     100
#define STRIDE          50
#define NUM_CHANNELS    6
#define INFERENCE_INTERVAL_MS 500

// Fixed normalization parameters (from training data)
const float MEAN[NUM_CHANNELS] = {
    0.1264401f, -0.44896827f, 0.31339646f,
    -6.25302836f, -4.83616366f, 1.83319164f
};

const float STD[NUM_CHANNELS] = {
    0.37286503f, 0.54804525f, 0.58096842f,
    45.61179818f, 45.7409695f, 37.52163652f
};

// Detection thresholds
#define TH_HIGH         0.50f
#define TH_LOW          0.40f
#define FALL_THRESHOLD_COUNT  2
#define ENERGY_THRESHOLD 2.5f
float calib_mean_acc[3] = {0};
float calib_mean_gyro[3] = {0};

// Buffers
float imu_buffer[WINDOW_SIZE][NUM_CHANNELS];
int buffer_idx = 0;
bool buffer_ready = false;

// State
bool alarm_triggered = false;
bool ble_ok = false;
int fall_counter = 0;
unsigned long last_inference = 0;

// LED
#define LED_RED   22
#define LED_GREEN 23
#define LED_BLUE  24

const char* class_labels[] = {
    "bending", "fall_backward", "fall_forward", "fall_left", "fall_right",
    "sitting_down", "sitting_still", "squatting", "standing_still", "standing_up", "walking"
};

// ============================================================================
// Normalization
// ============================================================================
// 启动时收集 100 个样本，计算当前静止状态的均值
// 修改 calibrate() 函数
void calibrate() {
    for (int i = 0; i < 100; i++) {
        if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
            float ax, ay, az, gx, gy, gz;
            IMU.readAcceleration(ax, ay, az);
            IMU.readGyroscope(gx, gy, gz);
            
            calib_mean_acc[0] += ax;
            calib_mean_acc[1] += ay;
            calib_mean_acc[2] += az;
            calib_mean_gyro[0] += gx;
            calib_mean_gyro[1] += gy;
            calib_mean_gyro[2] += gz;
            
            delay(10);
        }
    }
    calib_mean_acc[0] /= 100;
    calib_mean_acc[1] /= 100;
    calib_mean_acc[2] /= 100;
    calib_mean_gyro[0] /= 100;
    calib_mean_gyro[1] /= 100;
    calib_mean_gyro[2] /= 100;
    
    Serial.print("Accel offset: ");
    Serial.print(calib_mean_acc[0]); Serial.print(" ");
    Serial.print(calib_mean_acc[1]); Serial.print(" ");
    Serial.println(calib_mean_acc[2]);
    
    Serial.print("Gyro offset: ");
    Serial.print(calib_mean_gyro[0]); Serial.print(" ");
    Serial.print(calib_mean_gyro[1]); Serial.print(" ");
    Serial.println(calib_mean_gyro[2]);
}

// 修改 getNormalized() 函数
float getNormalized(float value, int ch) {
    if (ch < 3) {
        // 加速度：减去校准后的静止均值，除以固定标准差
        return (value - calib_mean_acc[ch]) / 0.1f;
    } else {
        // 陀螺仪：减去校准后的静止均值，除以固定标准差
        return (value - calib_mean_gyro[ch-3]) / 45.0f;
    }
}

// ============================================================================
// IMU Data Collection
// ============================================================================
void readIMU() {
    if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
        float ax, ay, az, gx, gy, gz;
        IMU.readAcceleration(ax, ay, az);
        IMU.readGyroscope(gx, gy, gz);
        
        imu_buffer[buffer_idx][0] = ax;
        imu_buffer[buffer_idx][1] = ay;
        imu_buffer[buffer_idx][2] = az;
        imu_buffer[buffer_idx][3] = gx;
        imu_buffer[buffer_idx][4] = gy;
        imu_buffer[buffer_idx][5] = gz;
        
        buffer_idx++;
        if (buffer_idx >= WINDOW_SIZE) {
            buffer_idx = 0;
            buffer_ready = true;
        }
    }
}

// ============================================================================
// Run Inference
// ============================================================================
int runInference() {
    if (!buffer_ready) return -1;
    
    float input_scale = model_input->params.scale;
    int input_zp = model_input->params.zero_point;
    int8_t* input_data = model_input->data.int8;
    
    for (int i = 0; i < WINDOW_SIZE; i++) {
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            float norm = getNormalized(imu_buffer[i][ch], ch);
            int quantized = (int)(norm / input_scale + input_zp);
            if (quantized > 127) quantized = 127;
            if (quantized < -128) quantized = -128;
            input_data[i * NUM_CHANNELS + ch] = (int8_t)quantized;
        }
    }
    
    if (interpreter->Invoke() != kTfLiteOk) return -1;
    
    float output_scale = model_output->params.scale;
    int output_zp = model_output->params.zero_point;
    int8_t* output_data = model_output->data.int8;
    
    float max_prob = -1;
    int pred = -1;
    for (int i = 0; i < 11; i++) {
        float prob = (output_data[i] - output_zp) * output_scale;
        if (prob > max_prob) {
            max_prob = prob;
            pred = i;
        }
    }
    return pred;
}

// ============================================================================
// Check if fall
// ============================================================================
bool isFall(int class_id) {
    return (class_id >= 1 && class_id <= 4);
}

// ============================================================================
// Calculate motion energy
// ============================================================================
float getEnergy() {
    float energy = 0;
    for (int i = 0; i < WINDOW_SIZE; i++) {
        // 使用归一化后的加速度值
        float norm_ax = getNormalized(imu_buffer[i][0], 0);
        float norm_ay = getNormalized(imu_buffer[i][1], 1);
        float norm_az = getNormalized(imu_buffer[i][2], 2);
        energy += fabs(norm_ax) + fabs(norm_ay) + fabs(norm_az);
    }
    return energy / WINDOW_SIZE;
}

// ============================================================================
// LED
// ============================================================================
void setLED(int r, int g, int b) {
    analogWrite(LED_RED, 255 - r);
    analogWrite(LED_GREEN, 255 - g);
    analogWrite(LED_BLUE, 255 - b);
}

// ============================================================================
// Alert
// ============================================================================
void sendAlert(int class_id) {
    Serial.println("========================================");
    Serial.print("⚠️ FALL DETECTED! Activity: ");
    Serial.println(class_labels[class_id]);
    Serial.println("========================================");
    if (ble_ok) {
        fallCharacteristic.writeValue("FALL");
    }
}

// ============================================================================
// Setup
// ============================================================================
void setup() {
    Serial.begin(115200);
    delay(2000);
    
    Serial.println("Fall Detection System");
    
    if (!IMU.begin()) {
        Serial.println("IMU failed!");
        while (1);
    }
    Serial.println("IMU ready");

    calibrate();
    
    pinMode(LED_RED, OUTPUT);
    pinMode(LED_GREEN, OUTPUT);
    pinMode(LED_BLUE, OUTPUT);
    setLED(0, 255, 0);
    
    // Load model
    static tflite::MicroErrorReporter micro_error_reporter;
    error_reporter = &micro_error_reporter;
    model = tflite::GetModel(fall_detect_model);
    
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
    interpreter->AllocateTensors();
    
    model_input = interpreter->input(0);
    model_output = interpreter->output(0);
    
    Serial.println("System Ready!");
    
    ble_ok = BLE.begin();
    if (ble_ok) {
        BLE.setLocalName("FallDetector");
        BLE.setAdvertisedService(fallService);
        fallService.addCharacteristic(fallCharacteristic);
        BLE.addService(fallService);
        fallCharacteristic.writeValue("Ready");
        BLE.advertise();
        Serial.println("BLE ready");
    }
}

// ============================================================================
// Loop
// ============================================================================
void loop() {
    if (ble_ok) BLE.poll();
    
    if (alarm_triggered) {
        delay(10);
        return;
    }
    
    readIMU();
    
    if (millis() - last_inference >= INFERENCE_INTERVAL_MS) {
        last_inference = millis();
        
        int pred = runInference();
        
        if (pred >= 0) {
            // 添加调试：打印第一个样本的原始值和归一化值
            static int debug_cnt = 0;
            if (debug_cnt++ % 50 == 0) {
                Serial.print("Raw: ");
                Serial.print(imu_buffer[0][0], 2); Serial.print(" ");
                Serial.print(imu_buffer[0][1], 2); Serial.print(" ");
                Serial.println(imu_buffer[0][2], 2);
                
                Serial.print("Norm: ");
                float nax = getNormalized(imu_buffer[0][0], 0);
                float nay = getNormalized(imu_buffer[0][1], 1);
                float naz = getNormalized(imu_buffer[0][2], 2);
                Serial.print(nax, 2); Serial.print(" ");
                Serial.print(nay, 2); Serial.print(" ");
                Serial.println(naz, 2);
            }
            float energy = getEnergy();
            bool moving = (energy > ENERGY_THRESHOLD);
            
            Serial.print("→ ");
            Serial.print(class_labels[pred]);
            Serial.print(" [");
            Serial.print(energy, 2);
            Serial.print("]");
            
            if (isFall(pred) && moving) {
                fall_counter++;
                Serial.print(" | FALL ");
                Serial.print(fall_counter);
                
                if (fall_counter >= FALL_THRESHOLD_COUNT) {
                    alarm_triggered = true;
                    sendAlert(pred);
                    for (int i = 0; i < 5; i++) {
                        setLED(255, 0, 0);
                        delay(200);
                        setLED(0, 0, 0);
                        delay(200);
                    }
                    setLED(255, 0, 0);
                } else {
                    setLED(255, 255, 0);  // Yellow
                }
            } else {
                fall_counter = 0;
                setLED(0, 255, 0);  // Green
            }
            Serial.println();
        }
    }
}