var internal = 100;

export fun double(x) {
    return x * 2;
}

export var pi = 3.14159;

fun helper() {
    return internal;
}

export fun getInternal() {
    return helper();
}
