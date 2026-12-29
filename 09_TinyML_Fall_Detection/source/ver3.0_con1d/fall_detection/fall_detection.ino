#include <Arduino.h>
#include "TensorFlowLite.h"
#include "tensorflow/lite/micro/all_ops_resolver.h"
#include "tensorflow/lite/micro/micro_error_reporter.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/version.h"
#include "fall_detect_model.h"
#include <Arduino_LSM9DS1.h>
#include <ArduinoBLE.h>

// ============================================================================
// TFLite Micro Configuration
// ============================================================================
constexpr int kTensorArenaSize = 80 * 1024;
uint8_t tensor_arena[kTensorArenaSize];

// Global TFLite objects
tflite::MicroErrorReporter micro_error_reporter;
tflite::AllOpsResolver tflOpsResolver;
const tflite::Model* model = nullptr;
tflite::MicroInterpreter* interpreter = nullptr;
TfLiteTensor* model_input = nullptr;
TfLiteTensor* model_output = nullptr;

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

// Detection thresholds
#define TH_HIGH         0.50f
#define TH_LOW          0.40f
#define FALL_THRESHOLD_COUNT  2
#define ENERGY_THRESHOLD 1.5f

// ============================================================================
// 动态范围调整参数 - 解决量化模型小数值问题
// ============================================================================
// 根据你的实际IMU范围调整（Arduino LSM9DS1 默认±4g 和 ±2000dps）
#define ACC_RANGE       4.0f    // 加速度计范围 ±4g
#define GYRO_RANGE      2000.0f // 陀螺仪范围 ±2000 dps

// 模型期望的输入范围（根据训练数据的实际范围设置）
// 如果你的训练数据范围不同，请修改这里
#define MODEL_ACC_RANGE 4.0f    // 模型期望的加速度范围
#define MODEL_GYRO_RANGE 2000.0f // 模型期望的陀螺仪范围

// 放大因子：将实际小信号放大到模型期望的范围
#define ACC_SCALE_FACTOR (MODEL_ACC_RANGE / ACC_RANGE)
#define GYRO_SCALE_FACTOR (MODEL_GYRO_RANGE / GYRO_RANGE)

// Buffers
float imu_buffer[WINDOW_SIZE][NUM_CHANNELS];
int buffer_idx = 0;
bool buffer_ready = false;

// State
bool alarm_triggered = false;
bool ble_ok = false;
int fall_counter = 0;
unsigned long last_inference = 0;

// Debug
bool debug_mode = true;
int debug_counter = 0;

// LED
#define LED_RED   22
#define LED_GREEN 23
#define LED_BLUE  24

const char* class_labels[] = {
    "bending", "fall_backward", "fall_forward", "fall_left", "fall_right",
    "sitting_down", "sitting_still", "squatting", "standing_still", "standing_up", "walking"
};

// ============================================================================
// 动态范围调整函数 - 核心修改
// ============================================================================
float scaleInputValue(float value, int channel) {
    // 根据通道类型应用不同的缩放
    if (channel < 3) {
        // 加速度计通道：放大到模型期望的范围
        float scaled = value * ACC_SCALE_FACTOR;
        // 限制范围，防止溢出
        if (scaled > MODEL_ACC_RANGE) scaled = MODEL_ACC_RANGE;
        if (scaled < -MODEL_ACC_RANGE) scaled = -MODEL_ACC_RANGE;
        return scaled;
    } else {
        // 陀螺仪通道：放大到模型期望的范围
        float scaled = value * GYRO_SCALE_FACTOR;
        if (scaled > MODEL_GYRO_RANGE) scaled = MODEL_GYRO_RANGE;
        if (scaled < -MODEL_GYRO_RANGE) scaled = -MODEL_GYRO_RANGE;
        return scaled;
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
// 打印量化参数用于调试
// ============================================================================
void printQuantizationParams() {
    Serial.println("\n=== Quantization Parameters ===");
    
    Serial.print("Input - scale: ");
    Serial.print(model_input->params.scale, 6);
    Serial.print(", zero_point: ");
    Serial.println(model_input->params.zero_point);
    
    Serial.print("Output - scale: ");
    Serial.print(model_output->params.scale, 6);
    Serial.print(", zero_point: ");
    Serial.println(model_output->params.zero_point);
    
    Serial.print("Input type: ");
    Serial.print(model_input->type);
    if (model_input->type == kTfLiteFloat32) {
        Serial.println(" (Float32)");
    } else if (model_input->type == kTfLiteInt8) {
        Serial.println(" (Int8)");
    } else {
        Serial.println(" (Other)");
    }
    
    Serial.print("Scale factors - ACC: ");
    Serial.print(ACC_SCALE_FACTOR, 3);
    Serial.print(", GYRO: ");
    Serial.println(GYRO_SCALE_FACTOR, 3);
    
    Serial.print("Model expects ACC range: ±");
    Serial.print(MODEL_ACC_RANGE, 1);
    Serial.println(" g");
    
    Serial.print("Model expects GYRO range: ±");
    Serial.print(MODEL_GYRO_RANGE, 0);
    Serial.println(" dps");
}

// ============================================================================
// Run Inference - 主要修改部分
// ============================================================================
int runInference() {
    if (!buffer_ready) return -1;
    
    // 获取输入张量信息
    float input_scale = model_input->params.scale;
    int input_zp = model_input->params.zero_point;
    int8_t* input_data = model_input->data.int8;
    
    // 调试：打印前几个原始值
    if (debug_mode && debug_counter < 10) {
        Serial.println("\n--- Debug Input Values ---");
        Serial.print("First sample raw: aX=");
        Serial.print(imu_buffer[0][0], 3);
        Serial.print(", aY=");
        Serial.print(imu_buffer[0][1], 3);
        Serial.print(", aZ=");
        Serial.print(imu_buffer[0][2], 3);
        Serial.print(", gX=");
        Serial.print(imu_buffer[0][3], 1);
        Serial.print(", gY=");
        Serial.print(imu_buffer[0][4], 1);
        Serial.print(", gZ=");
        Serial.println(imu_buffer[0][5], 1);
    }
    
    // 准备输入数据 - 应用缩放和量化
    for (int i = 0; i < WINDOW_SIZE; i++) {
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            // 1. 先缩放原始数据到模型期望的范围
            float scaled = scaleInputValue(imu_buffer[i][ch], ch);
            
            // 2. 量化
            int quantized = (int)(scaled / input_scale + input_zp);
            
            // 3. 限制在int8范围内
            if (quantized > 127) quantized = 127;
            if (quantized < -128) quantized = -128;
            
            input_data[i * NUM_CHANNELS + ch] = (int8_t)quantized;
        }
    }
    
    // 调试：打印量化后的值
    if (debug_mode && debug_counter < 10) {
        Serial.print("Quantified first 10 values: ");
        for (int i = 0; i < 10; i++) {
            Serial.print(input_data[i]);
            Serial.print(" ");
        }
        Serial.println();
        debug_counter++;
        if (debug_counter >= 10) {
            Serial.println("Debug mode will stop after 10 samples");
        }
    }
    
    // 执行推理
    if (interpreter->Invoke() != kTfLiteOk) {
        Serial.println("Invoke failed!");
        return -1;
    }
    
    // 解析输出
    float output_scale = model_output->params.scale;
    int output_zp = model_output->params.zero_point;
    int8_t* output_data = model_output->data.int8;
    
    // 找出最大概率的类别
    float max_prob = -1;
    int pred = -1;
    for (int i = 0; i < 11; i++) {
        float prob = (output_data[i] - output_zp) * output_scale;
        if (prob > max_prob) {
            max_prob = prob;
            pred = i;
        }
    }
    
    // 调试：打印输出概率
    if (debug_mode && debug_counter <= 10) {
        Serial.print("Model outputs: ");
        for (int i = 0; i < 11; i++) {
            float prob = (output_data[i] - output_zp) * output_scale;
            if (prob > 0.1) {
                Serial.print(class_labels[i]);
                Serial.print(":");
                Serial.print(prob, 2);
                Serial.print(" ");
            }
        }
        Serial.println();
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
        energy += fabs(imu_buffer[i][0]) + fabs(imu_buffer[i][1]) + fabs(imu_buffer[i][2]);
    }
    return energy / WINDOW_SIZE;
}

// ============================================================================
// LED Control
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
// 测试IMU范围
// ============================================================================
void testIMURange() {
    Serial.println("\n=== Testing IMU Range for 5 seconds ===");
    float min_vals[6] = {999, 999, 999, 99999, 99999, 99999};
    float max_vals[6] = {-999, -999, -999, -99999, -99999, -99999};
    
    unsigned long start = millis();
    int samples = 0;
    
    while (millis() - start < 5000) {
        if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
            float ax, ay, az, gx, gy, gz;
            IMU.readAcceleration(ax, ay, az);
            IMU.readGyroscope(gx, gy, gz);
            
            float vals[6] = {ax, ay, az, gx, gy, gz};
            for (int i = 0; i < 6; i++) {
                if (vals[i] < min_vals[i]) min_vals[i] = vals[i];
                if (vals[i] > max_vals[i]) max_vals[i] = vals[i];
            }
            samples++;
            delay(5);
        }
    }
    
    Serial.print("Samples collected: ");
    Serial.println(samples);
    Serial.println("ACC range (g):");
    Serial.print("  aX: [");
    Serial.print(min_vals[0], 3);
    Serial.print(", ");
    Serial.print(max_vals[0], 3);
    Serial.println("]");
    Serial.print("  aY: [");
    Serial.print(min_vals[1], 3);
    Serial.print(", ");
    Serial.print(max_vals[1], 3);
    Serial.println("]");
    Serial.print("  aZ: [");
    Serial.print(min_vals[2], 3);
    Serial.print(", ");
    Serial.print(max_vals[2], 3);
    Serial.println("]");
    Serial.println("GYRO range (dps):");
    Serial.print("  gX: [");
    Serial.print(min_vals[3], 1);
    Serial.print(", ");
    Serial.print(max_vals[3], 1);
    Serial.println("]");
    Serial.print("  gY: [");
    Serial.print(min_vals[4], 1);
    Serial.print(", ");
    Serial.print(max_vals[4], 1);
    Serial.println("]");
    Serial.print("  gZ: [");
    Serial.print(min_vals[5], 1);
    Serial.print(", ");
    Serial.print(max_vals[5], 1);
    Serial.println("]");
}

// ============================================================================
// Setup
// ============================================================================
void setup() {
    Serial.begin(115200);
    delay(2000);
    
    Serial.println("\n\nFall Detection System v2 - Scaled Input Version");
    Serial.println("===============================================");
    
    // 初始化IMU
    if (!IMU.begin()) {
        Serial.println("ERROR: IMU initialization failed!");
        while (1);
    }
    Serial.println("IMU initialized successfully");
    
    // 测试IMU范围
    testIMURange();
    
    // 初始化LED
    pinMode(LED_RED, OUTPUT);
    pinMode(LED_GREEN, OUTPUT);
    pinMode(LED_BLUE, OUTPUT);
    setLED(0, 255, 0);  // Green = ready
    
    // 加载模型
    model = tflite::GetModel(fall_detect_model);
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        Serial.println("ERROR: Model version mismatch!");
        while (1);
    }
    Serial.println("Model loaded successfully");
    
    // 创建解释器
    static tflite::MicroInterpreter static_interpreter(
        model, tflOpsResolver, tensor_arena, kTensorArenaSize, &micro_error_reporter);
    interpreter = &static_interpreter;
    
    // 分配张量
    if (interpreter->AllocateTensors() != kTfLiteOk) {
        Serial.println("ERROR: AllocateTensors failed!");
        while (1);
    }
    Serial.println("Tensors allocated successfully");
    
    // 获取输入输出张量
    model_input = interpreter->input(0);
    model_output = interpreter->output(0);
    
    // 打印量化参数
    printQuantizationParams();
    
    // 初始化BLE
    ble_ok = BLE.begin();
    if (ble_ok) {
        BLE.setLocalName("FallDetector");
        BLE.setAdvertisedService(fallService);
        fallService.addCharacteristic(fallCharacteristic);
        BLE.addService(fallService);
        fallCharacteristic.writeValue("Ready");
        BLE.advertise();
        Serial.println("BLE initialized and advertising");
    } else {
        Serial.println("Warning: BLE initialization failed");
    }
    
    Serial.println("\n✅ System Ready!");
    Serial.println("Waiting for IMU data...\n");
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
            float energy = getEnergy();
            bool moving = (energy > ENERGY_THRESHOLD);
            
            // 串口输出
            Serial.print("[");
            Serial.print(millis());
            Serial.print("] ");
            Serial.print(class_labels[pred]);
            Serial.print(" (E=");
            Serial.print(energy, 2);
            if (moving) {
                Serial.print(", moving");
            } else {
                Serial.print(", still");
            }
            Serial.print(")");
            
            // 跌倒检测逻辑
            if (isFall(pred) && moving) {
                fall_counter++;
                Serial.print(" | FALL COUNT: ");
                Serial.print(fall_counter);
                Serial.print("/");
                Serial.print(FALL_THRESHOLD_COUNT);
                
                if (fall_counter >= FALL_THRESHOLD_COUNT) {
                    alarm_triggered = true;
                    sendAlert(pred);
                    // 闪烁红灯
                    for (int i = 0; i < 5; i++) {
                        setLED(255, 0, 0);
                        delay(200);
                        setLED(0, 0, 0);
                        delay(200);
                    }
                    setLED(255, 0, 0);
                } else {
                    setLED(255, 255, 0);  // Yellow = potential fall
                }
            } else {
                fall_counter = 0;
                // 根据活动类型改变LED颜色
                if (pred == 10) { // walking
                    setLED(0, 0, 255);  // Blue
                } else if (pred == 6 || pred == 8) { // sitting_still or standing_still
                    setLED(0, 255, 0);  // Green
                } else {
                    setLED(0, 255, 255);  // Cyan for active
                }
            }
            Serial.println();
        } else {
            Serial.println("Inference failed!");
        }
    }
}