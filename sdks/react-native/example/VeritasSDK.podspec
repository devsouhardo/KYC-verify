Pod::Spec.new do |s|
  s.name             = 'VeritasSDK'
  s.version          = '0.1.0'
  s.summary          = 'Veritas iOS SDK exposed to CocoaPods for React Native hosts'
  s.description      = 'Local CocoaPods wrapper for the VeritasSDK SwiftPM target.'
  s.homepage         = 'https://github.com/ledgercross-team/veritas-serverless'
  s.license          = { :type => 'MIT' }
  s.author           = { 'Veritas' => 'support@veritas.example' }
  s.source           = { :git => 'https://github.com/ledgercross-team/veritas-serverless.git' }
  s.platform         = :ios, '14.0'
  s.swift_version    = '5.9'

  # The podspec lives beside the RN example, while the native implementation
  # remains the source of truth in the Swift package at sdks/ios.
  s.source_files        = 'Sources/VeritasSDK/**/*.{h,m,swift}'
  s.public_header_files = 'Sources/VeritasSDK/VeritasOfflineUploadQueue.h'
end
