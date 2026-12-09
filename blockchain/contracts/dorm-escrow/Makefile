default: build

all: test

test: build
	cargo test

build:
	stellar contract build --package dorm-escrow
	@ls -l ../../target/wasm32v1-none/release/dorm_escrow.wasm

fmt:
	cargo fmt --all

clean:
	cargo clean
