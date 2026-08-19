// ponytail: plain Kotlin/JVM scaffold so CI needs no Android SDK/license setup
// yet. G8.2 (CameraX capture module) switches this to com.android.library.
plugins {
    kotlin("jvm") version "1.9.24"
}

group = "com.veritas"
version = "0.1.0"

repositories {
    mavenCentral()
}

dependencies {
    testImplementation(kotlin("test"))
}

tasks.test {
    useJUnitPlatform()
}
