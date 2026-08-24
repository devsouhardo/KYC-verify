plugins {
    // Versionless here so this module composes cleanly as a Gradle subproject
    // (e.g. sdks/react-native's example host `include(':veritas-sdk')`),
    // which resolves plugins from the including build's own classpath and
    // conflicts if this file also pins a version. Standalone builds still get
    // a pinned version from settings.gradle.kts's pluginManagement below.
    id("com.android.library")
    kotlin("android")
}

android {
    namespace = "com.veritas.sdk"
    compileSdk = 35

    defaultConfig {
        minSdk = 24
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    sourceSets {
        getByName("main") { java.srcDirs("src/main/kotlin") }
        // testShared is the fake /j/* server, used by both the JVM unit tests
        // and the instrumented ones — written once, never shipped.
        getByName("test") { java.srcDirs("src/test/kotlin", "src/testShared/kotlin") }
        getByName("androidTest") { java.srcDirs("src/androidTest/kotlin", "src/testShared/kotlin") }
    }
    testOptions { unitTests.isIncludeAndroidResources = true }
}

dependencies {
    val camerax = "1.3.4"
    implementation("androidx.camera:camera-core:$camerax")
    implementation("androidx.camera:camera-camera2:$camerax")
    implementation("androidx.camera:camera-lifecycle:$camerax")
    implementation("androidx.camera:camera-view:$camerax")
    implementation("androidx.work:work-runtime:2.9.0")

    testImplementation(kotlin("test"))
    // android.jar stubs org.json for JVM unit tests; the real thing so the
    // parsing the SDK does on device is the parsing the tests exercise.
    testImplementation("org.json:json:20240303")

    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test:runner:1.6.2")
}
