fun make_counter() {
  var count = 0;
  fun counter() {
    count = count + 1;
    return count;
  }
  return counter;
}

var c = make_counter();
print c();
print c();
print c();
