plugins {
    // Versionless here so this module composes cleanly as a Gradle subproject
    // (e.g. sdks/react-native's example host `include(':veritas-sdk')`),
    // which resolves plugins from the including build's own classpath and
    // conflicts if this file also pins a version. Standalone builds still get
    // a pinned version from settings.gradle.kts's pluginManagement below.
    id("com.android.library")
    kotlin("android")
    `maven-publish`
    signing
}

group = providers.gradleProperty("GROUP").orElse("com.veritas").get()
version = providers.gradleProperty("VERSION").orElse("0.1.0").get()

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

// The publication is configured in the SDK module so it works both from this
// standalone project and when a host includes :veritas-sdk. Credentials and
// signing material are read only from CI environment variables. A local
// `publishReleasePublicationToMavenLocal` dry-run therefore never needs a
// secret, while a release tag cannot publish unsigned artifacts.
afterEvaluate {
    publishing {
        publications {
            create<MavenPublication>("release") {
                from(components["release"])
                groupId = project.group.toString()
                artifactId = "veritas-sdk"
                version = project.version.toString()
                pom {
                    name.set("Veritas Android SDK")
                    description.set("Native Android capture SDK for Veritas identity verification")
                    url.set("https://github.com/ledgercross-team/veritas-serverless")
                    licenses {
                        license {
                            name.set("MIT License")
                            url.set("https://opensource.org/licenses/MIT")
                        }
                    }
                    developers { developer { id.set("veritas") } }
                    scm {
                        connection.set("scm:git:https://github.com/ledgercross-team/veritas-serverless.git")
                        developerConnection.set("scm:git:ssh://git@github.com/ledgercross-team/veritas-serverless.git")
                        url.set("https://github.com/ledgercross-team/veritas-serverless")
                    }
                }
            }
        }
        repositories {
            maven {
                name = "central"
                url = uri(
                    providers.gradleProperty("MAVEN_CENTRAL_URL")
                        .orElse("https://ossrh-staging-api.central.sonatype.com/service/local/staging/deploy/maven2/")
                        .get(),
                )
                credentials {
                    username = providers.environmentVariable("MAVEN_CENTRAL_USERNAME")
                        .orElse(providers.environmentVariable("MAVEN_USERNAME"))
                        .orNull
                    password = providers.environmentVariable("MAVEN_CENTRAL_PASSWORD")
                        .orElse(providers.environmentVariable("MAVEN_PASSWORD"))
                        .orNull
                }
            }
        }
    }

    signing {
        val key = providers.environmentVariable("MAVEN_GPG_PRIVATE_KEY").orNull
        val passphrase = providers.environmentVariable("MAVEN_GPG_PASSPHRASE").orNull
        if (key != null && passphrase != null) {
            useInMemoryPgpKeys(key, passphrase)
        }
        // Unsigned Maven-local dry-runs are intentionally allowed. The release
        // workflow calls `verifyReleaseSigning` before any Central upload.
        setRequired(providers.environmentVariable("MAVEN_GPG_PRIVATE_KEY").isPresent)
        sign(publishing.publications["release"])
    }
}

tasks.register("verifyReleaseSigning") {
    group = "publishing"
    description = "Require Maven Central credentials and in-memory PGP signing material for a release."
    doLast {
        val required = listOf(
            "MAVEN_CENTRAL_USERNAME",
            "MAVEN_CENTRAL_PASSWORD",
            "MAVEN_GPG_PRIVATE_KEY",
            "MAVEN_GPG_PASSPHRASE",
        )
        val missing = required.filter { System.getenv(it).isNullOrBlank() }
        check(missing.isEmpty()) {
            "Refusing a Maven Central release without CI secrets: ${missing.joinToString(", ")}"
        }
    }
}
