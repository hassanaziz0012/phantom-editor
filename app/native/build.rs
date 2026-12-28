fn main() {
    slint_build::compile("ui/app.slint").unwrap();
    println!("cargo:rerun-if-changed=player/player.c");
    // FFMPEG_DIR: a static FFmpeg with only the decoders the player needs (see player/build-ffmpeg.sh)
    println!("cargo:rerun-if-env-changed=FFMPEG_DIR");
    let ff = std::env::var("FFMPEG_DIR").expect("set FFMPEG_DIR to the FFmpeg that player/build-ffmpeg.sh made");
    cc::Build::new().file("player/player.c").include(format!("{ff}/include")).opt_level(2).compile("player");
    println!("cargo:rustc-link-search=native={ff}/lib");
    for l in ["avformat", "avcodec", "swscale", "swresample", "avutil"] { println!("cargo:rustc-link-lib=static={l}") }
    for l in ["pulse-simple", "pulse", "m"] { println!("cargo:rustc-link-lib={l}") }
}
